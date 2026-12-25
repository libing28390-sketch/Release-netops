"""PostgreSQL-backed Telemetry configuration, capacity and publish service."""
from __future__ import annotations
import contextlib
import hashlib
import hmac
import ipaddress
import json
import logging
import os
import re
import secrets
import struct
import tempfile
import threading
import urllib.request
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from core.tenant_policy import DEFAULT_TENANT_ID, TENANT_ISOLATION_ENABLED, tenant_scope_for_user
from database import get_db_connection
from database.core import _USE_PG
from services.audit_service import log_audit_event
from services.rack_scope_service import allowed_resource_scope, device_scope_predicate

DEVICE_LIMIT = 50
SERIES_LIMIT = 25_000
SAMPLES_PER_SECOND_LIMIT = 5_000.0
MESSAGE_BYTES_LIMIT = 4 * 1024 * 1024
QUEUE_BYTES_LIMIT = 16 * 1024 * 1024 * 1024
RECEIVER_CONFIG_BYTES_LIMIT = 8 * 1024 * 1024
_TELEMETRY_COLLECTOR_ID = "telemetry-collector-local"
_METRIC_KEY = re.compile(r"^[A-Za-z][A-Za-z0-9_.-]{0,159}$")
_MAX_MAPPINGS = 256
_PUBLISH_RETRY_BASE_SECONDS = 30
_PUBLISH_RETRY_MAX_BACKOFF_SECONDS = 1800
logger = logging.getLogger("services.telemetry_config")
_SEEDED_LOCK = threading.Lock()
_SEEDED_TENANTS: set[tuple[str, str]] = set()
_SEEDED_TENANTS_MAXSIZE = 256

_PROFILE_COLS = "id, profile_key, vendor, platform, model_scope, version_scope, adapter_key, encoding, auth_mode, required_proto_version, min_interval_seconds, official_sources, support_status, is_system, created_at, updated_at"
_COLLECTOR_COLS = "id, name, collector_type, status, enabled, device_limit, series_limit, samples_per_second_limit, message_bytes_limit, queue_bytes_limit, receiver_config_bytes_limit"
_TLS_PUB_COLS = "id, tenant_id, name, fingerprint, valid_from, valid_until, version, status, created_at, updated_at"
_TLS_PUB_KEYS = tuple(_TLS_PUB_COLS.split(", "))
_CONFIG_COLS = "id, tenant_id, asset_id, device_id, collector_id, profile_id, credential_id, tls_profile_id, device_source_address, allowed_sources, enabled, revision, created_at, updated_at"
_JOB_COLS = "id, tenant_id, collector_id, device_config_id, subscription_id, action, desired_version, idempotency_key, state, error_code, attempt, created_at, updated_at"
_TEMPLATE_COLS = "id, tenant_id, profile_id, template_key, version, metric_mappings, estimated_series, default_interval_seconds, status, created_at, updated_at"
_SUB_COLS = "id, tenant_id, config_id, name, template_id, template_version, interval_seconds, path_filters, reserved_series, reserved_sample_rate, desired_enabled, revision, created_at, updated_at, deleted_at"
_SUB_S_COLS = ", ".join(f"s.{c}" for c in _SUB_COLS.split(", "))

class TelemetryServiceError(RuntimeError):
    def __init__(self, code: str, message: str, status_code: int = 422):
        super().__init__(message)
        self.code, self.message, self.status_code = code, message, status_code

def _require_postgres() -> None:
    if not _USE_PG:
        raise RuntimeError("Telemetry control-plane operations require PostgreSQL")

@contextlib.contextmanager
def _pg_conn(*, transactional: bool = False):
    _require_postgres()
    conn = get_db_connection()
    try:
        yield conn
    except Exception:
        if transactional:
            conn.rollback()
        raise
    finally:
        conn.close()

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _dict(row: Any) -> dict[str, Any]:
    if row is None:
        return {}
    if isinstance(row, dict):
        return dict(row)
    return {k: row[k] for k in row.keys()} if hasattr(row, "keys") else {}

def _json_value(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)):
        return value
    if not isinstance(value, str) or not value.strip():
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError, json.JSONDecodeError):
        return default

def _page_args(page: int, page_size: int) -> tuple[int, int]:
    return max(1, int(page)), max(1, min(int(page_size), 100))

def reset_official_seed_cache() -> None:
    """Clear the in-process official template seed cache (primarily for tests)."""
    with _SEEDED_LOCK:
        _SEEDED_TENANTS.clear()

def _db_seed_identity(conn) -> str:
    try:
        row = conn.execute(
            "SELECT current_database() AS db, current_schema() AS sch, "
            "(SELECT oid FROM pg_namespace WHERE nspname = current_schema()) AS sch_oid, "
            "(SELECT COUNT(*) FROM telemetry_protocol_profiles) AS p_cnt"
        ).fetchone()
        if row:
            is_map = isinstance(row, dict) or hasattr(row, "keys")
            vals = (row["db"], row["sch"], row["sch_oid"], row["p_cnt"]) if is_map else row[:4]
            return f"{vals[0]}:{vals[1]}:{vals[2]}:{int(vals[3] or 0) >= 12}"
    except Exception:
        pass
    return os.environ.get("DATABASE_URL", "default")

def _queue_bytes_limit() -> int:
    """Mirror the dedicated vmagent disk-queue bound from Docker Compose."""
    raw = os.environ.get("TELEMETRY_VMAGENT_MAX_DISK_USAGE", "16GiB").strip()
    m = re.fullmatch(r"(?i)(\d+(?:\.\d+)?)\s*(B|KB|MB|GB|TB|KiB|MiB|GiB|TiB)?", raw)
    if not m:
        return QUEUE_BYTES_LIMIT
    mult = {"b": 1, "kb": 1000, "mb": 1000**2, "gb": 1000**3, "tb": 1000**4, "kib": 1024, "mib": 1024**2, "gib": 1024**3, "tib": 1024**4}[(m.group(2) or "B").lower()]
    return max(1, int(float(m.group(1)) * mult))

def _audit_control_action(user: dict[str, Any], event_type: str, summary: str, target_type: str, target_id: str, details: dict[str, Any] | None = None) -> None:
    try:
        log_audit_event(
            event_type=event_type, category="monitoring", severity="info", status="success", summary=summary,
            actor_id=(user or {}).get("id"), actor_username=(user or {}).get("username", "system"),
            actor_role=(user or {}).get("role", "system"), target_type=target_type, target_id=target_id, details=details or {},
        )
    except Exception:
        logger.warning("Telemetry audit event could not be persisted", exc_info=True)

def ensure_receiver_status_token() -> str:
    """Create a private collector-to-control-plane status token on first boot."""
    token_path = Path(os.environ.get("TELEMETRY_STATUS_TOKEN_FILE", "/app/data/telemetry-control/status.token"))
    token_path.parent.mkdir(parents=True, exist_ok=True)
    try:
        fd = os.open(token_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return token_path.read_text(encoding="ascii").strip()
    token = secrets.token_urlsafe(48)
    with os.fdopen(fd, "w", encoding="ascii") as out:
        out.write(token)
        out.flush()
        os.fsync(out.fileno())
    return token

def validate_receiver_status_token(candidate: str) -> bool:
    try:
        stored = ensure_receiver_status_token()
    except OSError:
        return False
    return bool(candidate) and hmac.compare_digest(stored, str(candidate))

def _scope_where(conn, user: dict[str, Any], action: str, alias: str = "d") -> tuple[str, tuple[Any, ...]]:
    scope = allowed_resource_scope(conn, user, "asset", action)
    predicate, params = device_scope_predicate(scope, device_alias=alias)
    clauses, values = ([predicate] if predicate else []), list(params)
    if scope.tenant_id:
        clauses.append(f"COALESCE({alias}.tenant_id, 'tenant-default') = ?")
        values.append(scope.tenant_id)
    return " AND ".join(clauses or ["1 = 1"]), tuple(values)

def _load_device(conn, device_id: str, user: dict[str, Any], action: str = "view") -> dict[str, Any]:
    where, params = _scope_where(conn, user, action)
    row = conn.execute(
        f"SELECT d.id AS device_id, d.asset_id, d.tenant_id, d.hostname, d.ip_address, d.vendor, d.platform, d.version, "
        f"pa.asset_tag, pa.model, pa.site_id, pa.asset_type FROM devices d JOIN physical_assets pa ON pa.id = d.asset_id "
        f"WHERE d.id = ? AND d.asset_id IS NOT NULL AND {where}",
        (str(device_id), *params),
    ).fetchone()
    if not row:
        raise TelemetryServiceError("TELEMETRY_DEVICE_NOT_FOUND", "Device not found in the permitted asset scope", 404)
    device = _dict(row)
    actual_tenant = str(device.get("tenant_id") or DEFAULT_TENANT_ID)
    req_tenant = tenant_scope_for_user(user)
    if TENANT_ISOLATION_ENABLED and req_tenant and req_tenant != actual_tenant:
        raise TelemetryServiceError("TELEMETRY_DEVICE_NOT_FOUND", "Device not found in the permitted asset scope", 404)
    device["tenant_id"] = actual_tenant
    return device

def _profile(conn, profile_id: str) -> dict[str, Any]:
    row = conn.execute(f"SELECT {_PROFILE_COLS} FROM telemetry_protocol_profiles WHERE id = ?", (profile_id,)).fetchone()
    if not row:
        raise TelemetryServiceError("TELEMETRY_PROFILE_UNSUPPORTED", "Telemetry profile was not found", 404)
    item = _dict(row)
    item["official_sources"] = _json_value(item.get("official_sources"), [])
    return item

def _require_telemetry_collector(conn, collector_id: str, *, lock: bool = False) -> dict[str, Any]:
    if str(collector_id) != _TELEMETRY_COLLECTOR_ID:
        raise TelemetryServiceError("TELEMETRY_COLLECTOR_UNAVAILABLE", "Only the dedicated local Telemetry receiver is supported in this release", 409)
    item = _dict(conn.execute(f"SELECT {_COLLECTOR_COLS} FROM telemetry_collectors WHERE id = ?{' FOR UPDATE' if lock else ''}", (str(collector_id),)).fetchone())
    if not item:
        raise TelemetryServiceError("TELEMETRY_COLLECTOR_NOT_FOUND", "Telemetry collector not found", 404)
    if not bool(item.get("enabled")):
        raise TelemetryServiceError("TELEMETRY_COLLECTOR_UNAVAILABLE", "Telemetry collector is disabled", 409)
    if str(item.get("collector_type") or "").upper() != "LOCAL":
        raise TelemetryServiceError("TELEMETRY_COLLECTOR_UNAVAILABLE", "Only the local Telemetry receiver is supported in this release", 409)
    return item

def _collector_endpoint() -> dict[str, Any]:
    """Read the device-reachable endpoint configured for the local receiver."""
    raw_addr = os.environ.get("TELEMETRY_DEVICE_TARGET_ADDRESS", "").strip() or os.environ.get("TELEMETRY_DEFAULT_TARGET_ADDRESS", "").strip()
    raw_port = os.environ.get("TELEMETRY_GRPC_BIND_PORT", "").strip() or "10051"
    raw_bind = os.environ.get("TELEMETRY_GRPC_BIND_IP", "0.0.0.0").strip() or "0.0.0.0"
    valid_addr = False
    if raw_addr and len(raw_addr) <= 253 and not any(c.isspace() for c in raw_addr):
        try:
            ip = ipaddress.ip_address(raw_addr)
            valid_addr = not (ip.is_loopback or ip.is_link_local or ip.is_unspecified)
        except ValueError:
            host = raw_addr.rstrip(".")
            labels = host.split(".")
            valid_addr = host.casefold() != "localhost" and not host.casefold().endswith(".localhost") and bool(labels) and all(
                l and len(l) <= 63 and l[0].isalnum() and l[-1].isalnum() and all(c.isalnum() or c == "-" for c in l) for l in labels
            )
    try:
        bind_ip = ipaddress.ip_address(raw_bind)
        bind_ok = bind_ip.is_unspecified or not (bind_ip.is_loopback or bind_ip.is_link_local)
    except ValueError:
        bind_ok = False
    try:
        port = int(raw_port)
        valid_port = 1 <= port <= 65535
    except (TypeError, ValueError):
        port, valid_port = None, False
    configured = valid_addr and valid_port and bind_ok
    return {"target_address": raw_addr if configured else "", "grpc_port": port if configured else None, "endpoint_configured": configured}

def _require_collector_endpoint() -> dict[str, Any]:
    endpoint = _collector_endpoint()
    if not endpoint["endpoint_configured"]:
        raise TelemetryServiceError(
            "TELEMETRY_COLLECTOR_ENDPOINT_UNCONFIGURED",
            "Bind gRPC to a device-reachable interface or 0.0.0.0, publish/map that port, and set a reachable TELEMETRY_DEVICE_TARGET_ADDRESS plus TELEMETRY_GRPC_BIND_PORT before enabling Telemetry",
            409,
        )
    return endpoint

def validate_collector_endpoint(collector_id: str, user: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001
    """Validate the environment-backed endpoint without attempting to edit it."""
    with _pg_conn() as conn:
        _require_telemetry_collector(conn, collector_id)
        ep = _collector_endpoint()
        return {
            "collector_id": collector_id, "valid": ep["endpoint_configured"], **ep,
            "error_code": "" if ep["endpoint_configured"] else "TELEMETRY_COLLECTOR_ENDPOINT_UNCONFIGURED",
            "message": "" if ep["endpoint_configured"] else "Bind gRPC to a device-reachable interface or 0.0.0.0, publish/map that port, and set a reachable advertised address and gRPC port.",
        }

def _parse_prometheus_int_metric(metrics_text: str, pattern: str) -> int | None:
    m = re.search(pattern, metrics_text, flags=re.MULTILINE)
    if not m:
        return None
    try:
        return int(float(m.group(1)))
    except (TypeError, ValueError):
        return None

def _empty_runtime_health(checked_at: str | None = None) -> dict[str, Any]:
    return {"listener_online": False, "checked_at": checked_at or _now(), "accepted_messages": None, "rejected_messages": None, "forwarded_samples": None, "uptime_seconds": None}

def _probe_receiver_runtime_health() -> dict[str, Any]:
    """Probe local Telemetry gRPC receiver /health and /metrics endpoints (1.5s fail-safe)."""
    base_url = os.environ.get("TELEMETRY_HEALTH_URL", "http://127.0.0.1:10052").strip().rstrip("/") or "http://127.0.0.1:10052"
    snapshot = _empty_runtime_health()
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with opener.open(f"{base_url}/health", timeout=1.5) as resp:
            if not (200 <= int(getattr(resp, "status", 200)) < 300):
                return snapshot
        snapshot["listener_online"] = True
    except Exception:
        return snapshot
    try:
        with opener.open(f"{base_url}/metrics", timeout=1.5) as resp:
            if 200 <= int(getattr(resp, "status", 200)) < 300:
                body = resp.read().decode("utf-8", errors="replace")
                for key, pat in (
                    ("accepted_messages", r'^nexora_telemetry_receiver_messages_total\{status="accepted"\}\s+([0-9eE.+_-]+)$'),
                    ("rejected_messages", r'^nexora_telemetry_receiver_messages_total\{status="rejected"\}\s+([0-9eE.+_-]+)$'),
                    ("forwarded_samples", r'^nexora_telemetry_receiver_samples_total\s+([0-9eE.+_-]+)$'),
                    ("uptime_seconds", r'^nexora_telemetry_receiver_uptime_seconds\s+([0-9eE.+_-]+)$'),
                ):
                    snapshot[key] = _parse_prometheus_int_metric(body, pat)
    except Exception:
        logger.debug("Telemetry receiver /metrics probe failed while /health was online", exc_info=True)
    return snapshot

def list_telemetry_collectors(user: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001
    with _pg_conn() as conn:
        rows = conn.execute(f"SELECT {_COLLECTOR_COLS} FROM telemetry_collectors ORDER BY name, id").fetchall()
        local_health: dict[str, Any] | None = None
        items = []
        for row in rows:
            item = _dict(row)
            if str(item.get("collector_type") or "").upper() == "LOCAL":
                local_health = local_health if local_health is not None else _probe_receiver_runtime_health()
                runtime_health = dict(local_health)
            else:
                runtime_health = _empty_runtime_health()
            items.append({
                "id": item.get("id"), "name": item.get("name"), "collector_type": item.get("collector_type"),
                "status": item.get("status"), "enabled": bool(item.get("enabled")),
                "device_limit": int(item.get("device_limit") or DEVICE_LIMIT),
                "series_limit": int(item.get("series_limit") or SERIES_LIMIT),
                "samples_per_second_limit": float(item.get("samples_per_second_limit") or SAMPLES_PER_SECOND_LIMIT),
                "message_bytes_limit": int(item.get("message_bytes_limit") or MESSAGE_BYTES_LIMIT),
                "queue_bytes_limit": _queue_bytes_limit(), "runtime_health": runtime_health, **_collector_endpoint(),
            })
        return {"items": items}

def _known_device_value(value: Any) -> bool:
    return str(value or "").strip().casefold() not in {"", "unknown", "unrecognized", "未识别", "n/a", "na", "none", "null", "-"}

def _h3c_release_pending(profile: dict[str, Any], version: str) -> bool:
    scope = str(profile.get("version_scope") or "")
    if "7.1" in scope or "comware" in scope.casefold():
        return False
    return (
        str(profile.get("vendor") or "").casefold() == "h3c"
        and any(re.match(r"R[\dx]{4}", item.strip(), re.IGNORECASE) for item in re.split(r"[,/;]", scope))
        and bool(re.fullmatch(r"(?:Comware\s+)?V?\d+(?:\.\d+)+", version, re.IGNORECASE))
    )

_VERSION_SCOPE_PATTERNS: dict[str, str] = {
    "7.1.x": r"(?:\b7\.1\b|\bcmw710\b|\br6\d{3}\b)",
    "comware v7": r"(?:\b7\.1\b|\bcmw710\b|\br6\d{3}\b)",
    "cmw710": r"(?:\b7\.1\b|\bcmw710\b|\br6\d{3}\b)",
    "vrp": r"\bv[2368]00r\d{3}",
    "vrp8": r"\bv[2368]00r\d{3}",
    "v600": r"\bv600r\d{3}",
    "ios-xe": r"(?:\bios[\s_-]?xe\b|\b16\.12\b|\b17\.\d+)",
    "iosxe": r"(?:\bios[\s_-]?xe\b|\b16\.12\b|\b17\.\d+)",
    "nx-os": r"(?:\bnx[\s_-]?os\b|\b9\.3\b|\b10\.\d+)",
    "nxos": r"(?:\bnx[\s_-]?os\b|\b9\.3\b|\b10\.\d+)",
    "ios-xr": r"(?:\bios[\s_-]?xr\b|\b6\.[5-9]\b|\b7\.\d+\b|\b24\.\d+)",
    "iosxr": r"(?:\bios[\s_-]?xr\b|\b6\.[5-9]\b|\b7\.\d+\b|\b24\.\d+)",
}

def _version_scope_matches(scope: str, version: str) -> bool:
    """Match documented x wildcards across Huawei VRP/V600, H3C Comware, and Cisco MDT platforms."""
    scope = scope.strip().casefold()
    v_clean = version.strip().casefold()
    if pat := _VERSION_SCOPE_PATTERNS.get(scope):
        return bool(re.search(pat, v_clean, re.IGNORECASE))
    if re.fullmatch(r"\d+\.x", scope):
        return bool(re.search(rf"\b{re.escape(scope.split('.', 1)[0])}\.\d+", v_clean, re.IGNORECASE))
    if re.match(r"r[\dx]{4}", scope):
        version = re.sub(r"\brelease\s+(?=\d)", "r", version, flags=re.IGNORECASE)
        if scope == "r6717pxx-6w101":
            return bool(re.search(r"(?:\br6717(?:p\d{2})?\b|\b7\.1\.)", version, re.IGNORECASE))
    pattern = re.sub(r"x+", lambda m: f"[0-9a-z]{{{len(m.group(0))}}}", re.escape(scope))
    return bool(re.search(pattern, version, flags=re.IGNORECASE))

def _normalize_hardware_token(value: str) -> str:
    """Strip marketing/vendor prefixes and non-alphanumeric delimiters."""
    s = re.sub(r"\[[^\]]+\]", "", str(value or ""))
    s = re.sub(r"\bnetengine\s*(?=\d)", "ne", s, flags=re.IGNORECASE)
    s = re.sub(r"\b(?:cloudengine|netengine|hisecengine|airengine|secpath|h3c|huawei)\b", "", s, flags=re.IGNORECASE)
    return re.sub(r"[^a-z0-9]", "", s.casefold())

def _model_scope_token_matches(raw_token: str, raw_model: str) -> bool:
    """Match exact SKU tokens, base family tokens, and 00/000-series wildcards."""
    token, model = _normalize_hardware_token(raw_token), _normalize_hardware_token(raw_model)
    if not token or not model:
        return False
    if token in model:
        return True
    if "[" in str(raw_token or ""):
        base = _normalize_hardware_token(str(raw_token).split("-")[0])
        if len(base) >= 4 and base in model:
            return True
    for pat, digits in ((r"([a-z]+\d{1,3})00(?:[a-z]{1,4})?", 2), (r"([a-z]+\d)000(?:[a-z]{1,4})?", 3)):
        if (m := re.fullmatch(pat, token)) and re.search(rf"{re.escape(m.group(1))}\d{{{digits}}}", model):
            return True
    return False

def _validate_profile_vendor(profile: dict[str, Any], device: dict[str, Any]) -> None:
    if str(device.get("vendor") or "").casefold() != str(profile.get("vendor") or "").casefold():
        raise TelemetryServiceError("TELEMETRY_PROFILE_UNSUPPORTED", "Telemetry profile vendor does not match the device")

def _validate_profile_device(profile: dict[str, Any], device: dict[str, Any]) -> None:
    _validate_profile_vendor(profile, device)
    if str(profile.get("support_status") or "UNKNOWN").upper() == "UNSUPPORTED":
        raise TelemetryServiceError("TELEMETRY_PROFILE_UNSUPPORTED", "Telemetry profile is marked unsupported")

def _validate_profile_known_scope(profile: dict[str, Any], device: dict[str, Any], *, draft: bool = False) -> str:
    """Reject known model/version mismatches and report missing identity fields."""
    _validate_profile_device(profile, device)
    pending: list[str] = []
    model_scope, model = str(profile.get("model_scope") or "").casefold(), str(device.get("model") or "").casefold()
    if model_scope:
        if not _known_device_value(model):
            pending.append("model")
        elif not any(_model_scope_token_matches(t.strip(), model) for t in re.split(r"[,/;]", model_scope) if t.strip()):
            if draft:
                return "MISMATCH"
            raise TelemetryServiceError("TELEMETRY_PROFILE_UNSUPPORTED", "Device model is outside the documented profile scope")
    version_scope, version = str(profile.get("version_scope") or "").strip(), str(device.get("version") or "").strip()
    if version_scope:
        if not _known_device_value(version) or _h3c_release_pending(profile, version):
            pending.append("version")
        elif not any(_version_scope_matches(t.strip().casefold(), version.casefold()) for t in re.split(r"[,/;]", version_scope) if t.strip()):
            if draft:
                return "MISMATCH"
            raise TelemetryServiceError("TELEMETRY_VERSION_UNVERIFIED", "Device software version is outside the documented profile scope")
    return "IDENTIFICATION_PENDING" if pending else "MATCHED"

def _profile_identification_fields(profile: dict[str, Any], device: dict[str, Any]) -> list[str]:
    missing = ["model"] if profile.get("model_scope") and not _known_device_value(device.get("model")) else []
    version = str(device.get("version") or "").strip()
    if profile.get("version_scope") and (not _known_device_value(version) or _h3c_release_pending(profile, version)):
        missing.append("version")
    return missing

def _profile_match_message(state: str, *, for_get: bool = False) -> str:
    if state == "IDENTIFICATION_PENDING":
        return "设备型号或软件版本待识别；当前配置保持停用，启用前请人工核对。"
    if state == "MATCHED":
        return "设备型号和软件版本符合协议档案范围。"
    return "设备型号或软件版本与协议档案范围不匹配。" if for_get else "设备型号或软件版本超出协议档范围；当前仅可登记停用配置。"

def _normalize_device_source_address(value: Any) -> str | None:
    if value is None or not str(value).strip():
        return None
    try:
        return str(ipaddress.ip_address(str(value).strip()))
    except ValueError as exc:
        raise TelemetryServiceError("TELEMETRY_SOURCE_INVALID", "Device source address must be an IP address") from exc

def _validate_allowed_sources(raw: list[str]) -> list[str]:
    normalized: list[str] = []
    for value in raw:
        try:
            text = str(ipaddress.ip_address(str(value).strip()))
        except ValueError as exc:
            raise TelemetryServiceError("TELEMETRY_SOURCE_INVALID", "Allowed source must be an IP address") from exc
        if text not in normalized:
            normalized.append(text)
    if len(normalized) > 32:
        raise TelemetryServiceError("TELEMETRY_SOURCE_INVALID", "No more than 32 source addresses may be configured")
    return normalized

def _mapping_payload(mapping: Any) -> dict[str, Any]:
    if hasattr(mapping, "model_dump"):
        return mapping.model_dump(mode="json")
    if isinstance(mapping, dict):
        return dict(mapping)
    raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "Telemetry metric mapping must be an object")

def _validate_template_mappings(mappings: list[Any]) -> list[dict[str, Any]]:
    if len(mappings) > _MAX_MAPPINGS:
        raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "Telemetry template contains too many metric mappings")
    result: list[dict[str, Any]] = []
    keys, rendered_names = set(), set()
    for raw in mappings:
        item = _mapping_payload(raw)
        key, spath, sfield = (str(item.get(f) or "").strip() for f in ("metric_key", "source_path", "source_field"))
        if not _METRIC_KEY.fullmatch(key) or not spath or not sfield:
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "Each metric mapping needs a valid key, source path and JSON field")
        if key.casefold() in keys:
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "Metric keys must be unique within a template")
        keys.add(key.casefold())
        norm_k = re.sub(r"[^a-zA-Z0-9_]", "_", key).lower()
        rname = norm_k if norm_k.startswith("nexora_telemetry_") else f"nexora_telemetry_{norm_k}"
        if rname in rendered_names:
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "Metric keys must produce unique Prometheus names")
        rendered_names.add(rname)
        support = str(item.get("support_status") or "UNKNOWN").upper()
        if support not in {"DOCUMENTED", "SAMPLE_VERIFIED", "DEVICE_VERIFIED", "UNSUPPORTED", "UNKNOWN"}:
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "Metric mapping support status is invalid")
        if support in {"DOCUMENTED", "SAMPLE_VERIFIED", "DEVICE_VERIFIED"} and not (item.get("evidence") or []):
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "Supported metric mappings require evidence")
        if item.get("counter_bits") is not None:
            try:
                bits = int(item["counter_bits"])
            except (TypeError, ValueError):
                raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "counter_bits must be between 1 and 64") from None
            if not 1 <= bits <= 64 or str(item.get("value_type") or "").casefold() != "counter":
                raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "counter_bits is valid only for counters and must be between 1 and 64")
        vtype = str(item.get("value_type") or "").strip().casefold()
        unit = str(item.get("unit") or "").strip()
        ts_sem = str(item.get("source_timestamp_semantics") or "").strip().casefold()
        item.update(
            value_type=vtype if vtype in {"gauge", "counter"} else "unknown",
            unit=unit[:64] if unit else "unknown",
            source_timestamp_semantics=ts_sem[:64] if ts_sem else "unknown",
            metric_key=key, source_path=spath, source_field=sfield, support_status=support,
        )
        result.append(item)
    return result

def _mapping(k: str, path: str, field: str, vtype: str, unit: str, pkm: dict[str, str], ss: str, ev: list[str], bits: int | None = None) -> dict[str, Any]:
    res: dict[str, Any] = {
        "metric_key": k, "source_path": path, "source_field": field, "value_type": vtype, "unit": unit,
        "primary_key_mapping": pkm, "source_timestamp_semantics": "sample", "support_status": ss, "evidence": ev,
    }
    if bits is not None:
        res["counter_bits"] = bits
    return res

def _build_doc_mappings(specs: list[tuple[Any, ...]], ev: list[str]) -> list[dict[str, Any]]:
    return [_mapping(s[0], s[1], s[2], s[3], s[4], s[5], "DOCUMENTED", ev, s[6] if len(s) > 6 else None) for s in specs]

def _official_huawei_mappings(profile_key: str = "") -> list[dict[str, Any]]:
    ev = ["https://info.support.huawei.com/info-finder/encyclopedia/zh/Telemetry.html", "Huawei CloudEngine gRPC Dial-out JSON/GPB 官方 YANG 传感器路径规范"]
    pkey = str(profile_key or "").casefold()
    if "v600" in pkey:
        vev = ev + ["https://support.huawei.com/enterprise/zh/doc/EDOC1100332908", "Huawei V600 CloudEngine S5700/S6700 YANG 2.0 短横线传感器路径规范"]
        if_pk = {"interface_name": "name|if-name"}
        return _build_doc_mappings([
            ("huawei_cpu_system_usage", "huawei-cpu-memory:cpu-memory/board-cpu-infos/board-cpu-info", "board-cpu-infos.board-cpu-info[*].system-cpu-usage", "gauge", "percent", {"cpu_position": "position|slot-id"}),
            ("huawei_memory_os_usage", "huawei-cpu-memory:cpu-memory/board-memory-infos/board-memory-info", "board-memory-infos.board-memory-info[*].os-memory-usage", "gauge", "percent", {"memory_position": "position|slot-id"}),
            ("huawei_interface_rx_bytes", "huawei-ifm:ifm/interfaces/interface/common-statistics", "interfaces.interface[*].common-statistics.receive-byte|interfaces.interface[*].common-statistics.in-octets", "counter", "bytes", if_pk, 64),
            ("huawei_interface_tx_bytes", "huawei-ifm:ifm/interfaces/interface/common-statistics", "interfaces.interface[*].common-statistics.send-byte|interfaces.interface[*].common-statistics.out-octets", "counter", "bytes", if_pk, 64),
            ("huawei_interface_rx_errors", "huawei-ifm:ifm/interfaces/interface/mib-statistics", "interfaces.interface[*].mib-statistics.receive-error-packet|interfaces.interface[*].common-statistics.receive-error-packet", "counter", "packets", if_pk, 64),
            ("huawei_interface_tx_drops", "huawei-ifm:ifm/interfaces/interface/mib-statistics", "interfaces.interface[*].mib-statistics.send-drop-packet|interfaces.interface[*].common-statistics.send-drop-packet", "counter", "packets", if_pk, 64),
            ("huawei_interface_speed_bps", "huawei-ifm:ifm/interfaces/interface", "interfaces.interface[*].bandwidth|interfaces.interface[*].speed|interfaces.interface[*].if-speed", "gauge", "bits_per_second", if_pk),
            ("huawei_optical_rx_power_dbm", "huawei-devm:devm/ports/port/optical-info", "ports.port[*].optical-info.rx-power", "gauge", "dbm", {"port_position": "position"}),
            ("huawei_optical_tx_power_dbm", "huawei-devm:devm/ports/port/optical-info", "ports.port[*].optical-info.tx-power", "gauge", "dbm", {"port_position": "position"}),
            ("huawei_board_temperature_celsius", "huawei-devm:devm/temperature-infos/temperature-info", "temperature-infos.temperature-info[*].current-temperature", "gauge", "celsius", {"sensor_position": "position"}),
            ("huawei_fan_speed_rpm", "huawei-devm:devm/fans/fan", "fans.fan[*].speed", "gauge", "rpm", {"fan_position": "position"}),
        ], vev)
    if_pk = {"interface_name": "ifName"}
    specs: list[tuple[Any, ...]] = [
        ("huawei_cpu_system_usage", "huawei-devm:devm/cpuInfos/cpuInfo", "cpuInfos.cpuInfo[*].systemCpuUsage", "gauge", "percent", {"cpu_position": "position"}),
        ("huawei_memory_os_usage", "huawei-devm:devm/memoryInfos/memoryInfo", "memoryInfos.memoryInfo[*].osMemoryUsage", "gauge", "percent", {"memory_position": "position"}),
        ("huawei_interface_rx_bytes", "huawei-ifm:ifm/interfaces/interface/ifStatistics", "interfaces.interface[*].ifStatistics.receiveByte", "counter", "bytes", if_pk, 64),
        ("huawei_interface_tx_bytes", "huawei-ifm:ifm/interfaces/interface/ifStatistics", "interfaces.interface[*].ifStatistics.sendByte", "counter", "bytes", if_pk, 64),
        ("huawei_interface_rx_errors", "huawei-ifm:ifm/interfaces/interface/ifStatistics", "interfaces.interface[*].ifStatistics.receiveErrorPacket", "counter", "packets", if_pk, 64),
        ("huawei_interface_tx_drops", "huawei-ifm:ifm/interfaces/interface/ifStatistics", "interfaces.interface[*].ifStatistics.sendDropPacket", "counter", "packets", if_pk, 64),
        ("huawei_interface_speed_bps", "huawei-ifm:ifm/interfaces/interface", "interfaces.interface[*].ifSpeed", "gauge", "bits_per_second", if_pk),
        ("huawei_optical_rx_power_dbm", "huawei-devm:devm/ports/port/opticalInfo", "ports.port[*].opticalInfo.rxPower", "gauge", "dbm", {"port_position": "position"}),
        ("huawei_optical_tx_power_dbm", "huawei-devm:devm/ports/port/opticalInfo", "ports.port[*].opticalInfo.txPower", "gauge", "dbm", {"port_position": "position"}),
        ("huawei_board_temperature_celsius", "huawei-devm:devm/temperatureInfos/temperatureInfo", "temperatureInfos.temperatureInfo[*].currentTemperature", "gauge", "celsius", {"sensor_position": "position"}),
        ("huawei_fan_speed_rpm", "huawei-devm:devm/fans/fan", "fans.fan[*].speed", "gauge", "rpm", {"fan_position": "position"}),
    ]
    if not pkey or "ce6800" in pkey:
        specs.extend([
            ("huawei_qos_queue_discarded_packets", "huawei-qos:qos/qosPortQueueStatInfos/qosPortQueueStatInfo", "qosPortQueueStatInfos.qosPortQueueStatInfo[*].discardedPackets", "counter", "packets", if_pk, 64),
            ("huawei_pfc_rx_pause_frames", "huawei-dcb:dcb/pfcPortStatistics/pfcPortStatistic", "pfcPortStatistics.pfcPortStatistic[*].rxPauseFrames", "counter", "frames", if_pk, 64),
        ])
    return _build_doc_mappings(specs, ev)

def _official_h3c_mappings(profile_key: str = "") -> list[dict[str, Any]]:
    ev = ["https://www.h3c.com/cn/d_202504/2397915_30005_0.htm", "https://www.h3c.com/cn/d_202606/2861049_30005_0.htm", "H3C Comware V7 gRPC Dial-out JSON 官方传感器路径规范"]
    pkey, if_pk, buf_pk = str(profile_key or "").casefold(), {"interface_name": "Name"}, {"interface_name": "InterfaceName"}
    specs: list[tuple[Any, ...]] = [
        ("h3c_cpu_usage_percent", "device/cpus", "notification.Device.CPUs[*].CPUUsage", "gauge", "percent", {"cpu_slot": "Slot"}),
        ("h3c_memory_usage_percent", "diagnostic/memories", "notification.Diagnostic.Memories[*].UsedRatio", "gauge", "percent", {"memory_slot": "Slot"}),
        ("h3c_interface_oper_status", "ifmgr/interfaces", "notification.Ifmgr.Interfaces[*].OperStatus", "gauge", "state", if_pk),
        ("h3c_interface_in_octets", "ifmgr/statistics", "notification.Ifmgr.Statistics[*].InOctets", "counter", "bytes", if_pk, 64),
        ("h3c_interface_out_octets", "ifmgr/statistics", "notification.Ifmgr.Statistics[*].OutOctets", "counter", "bytes", if_pk, 64),
        ("h3c_interface_in_errors", "ifmgr/statistics", "notification.Ifmgr.Statistics[*].InErrors", "counter", "packets", if_pk, 64),
        ("h3c_interface_out_discards", "ifmgr/statistics", "notification.Ifmgr.Statistics[*].OutDiscards", "counter", "packets", if_pk, 64),
        ("h3c_optical_rx_power_dbm", "device/transceivers", "notification.Device.Transceivers[*].RxPower", "gauge", "dbm", if_pk),
        ("h3c_optical_tx_power_dbm", "device/transceivers", "notification.Device.Transceivers[*].TxPower", "gauge", "dbm", if_pk),
        ("h3c_board_temperature_celsius", "device/physicalentities", "notification.Device.PhysicalEntities[*].Temperature", "gauge", "celsius", {"entity_name": "Name"}),
        ("h3c_device_max_mtu", "ifmgr/devicecapabilities", "notification.Ifmgr.DeviceCapabilities.MaxMTU", "gauge", "bytes", {}),
        ("h3c_syslog_buffer_size", "Syslog/LogBuffer", "notification.Syslog.LogBuffer.BufferSize", "gauge", "entries", {}),
    ]
    if "sec_wlan" in pkey:
        specs.extend([
            ("h3c_fw_active_sessions", "session/statistics", "notification.Session.Statistics.CurrentSessions", "gauge", "sessions", {}),
            ("h3c_wlan_online_ap_count", "wlan/apstatistics", "notification.WLAN.APStatistics.OnlineAPCount", "gauge", "count", {}),
        ])
    elif not pkey or "s6850" in pkey or pkey == "h3c_grpc_dialout_json_v2":
        specs.extend([
            ("h3c_qos_buffer_used_bytes", "buffermonitor/bufferusages", "notification.BufferMonitor.BufferUsages[*].UsedBytes", "gauge", "bytes", buf_pk),
            ("h3c_pfc_headroom_used_bytes", "buffermonitor/headroomusages", "notification.BufferMonitor.HeadroomUsages[*].UsedBytes", "gauge", "bytes", buf_pk),
            ("h3c_qos_egress_drop_packets", "buffermonitor/egressdrops", "notification.BufferMonitor.EgressDrops[*].DropPackets", "counter", "packets", buf_pk, 64),
        ])
    return _build_doc_mappings(specs, ev)

def _official_cisco_mappings(profile_key: str = "") -> list[dict[str, Any]]:
    pkey = str(profile_key or "").casefold()
    if "nxos" in pkey:
        ev = ["https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/104x/programmability/cisco-nexus-9000-series-nx-os-programmability-guide-104x/m-telemetry.html", "Cisco NX-OS Model-Driven Telemetry (MDT) gRPC Dial-out kvGPB/JSON 官方路径规范"]
        if_pk = {"interface_name": "keys.id|keys.name|keys.dn|content.id"}
        return _build_doc_mappings([
            ("cisco_cpu_usage_percent", "sys/procsys", "rows[*].content.cpuPct|rows[*].content.sysload.cpuPct|rows[*].content.userPct|data_json[*].content.cpuPct", "gauge", "percent", {"cpu_scope": "keys.dn|keys.id|content.id"}),
            ("cisco_memory_usage_percent", "sys/procsys", "rows[*].content.memUsedPct|rows[*].content.sysmem.usedPct|rows[*].content.used-percent|data_json[*].content.memUsedPct", "gauge", "percent", {"memory_scope": "keys.dn|keys.id|content.id"}),
            ("cisco_interface_in_octets", "sys/intf", "rows[*].content.in-octets|rows[*].content.rxb|rows[*].content.rxBytes|rows[*].content.dbgIfIn.octets|data_json[*].content.in-octets", "counter", "bytes", if_pk, 64),
            ("cisco_interface_out_octets", "sys/intf", "rows[*].content.out-octets|rows[*].content.txb|rows[*].content.txBytes|rows[*].content.dbgIfOut.octets|data_json[*].content.out-octets", "counter", "bytes", if_pk, 64),
            ("cisco_interface_in_errors", "sys/intf", "rows[*].content.in-errors|rows[*].content.rxErrors|rows[*].content.dbgIfIn.errors|data_json[*].content.in-errors", "counter", "packets", if_pk, 64),
            ("cisco_interface_out_discards", "sys/intf", "rows[*].content.out-discards|rows[*].content.txDiscards|rows[*].content.dbgIfOut.discards|data_json[*].content.out-discards", "counter", "packets", if_pk, 64),
            ("cisco_board_temperature_celsius", "sys/ch", "rows[*].content.currTemp|rows[*].content.temp|rows[*].content.current-reading|data_json[*].content.currTemp", "gauge", "celsius", {"sensor_name": "keys.id|keys.dn|keys.name|content.id"}),
        ], ev)
    if "iosxr" in pkey:
        ev = ["https://www.cisco.com/c/en/us/td/docs/iosxr/asr9000/telemetry/b-telemetry-cg-asr9000-79x.html", "Cisco IOS-XR Model-Driven Telemetry (MDT) gRPC Dial-out kvGPB/JSON 官方路径规范"]
        if_pk, nd_pk = {"interface_name": "keys.interface-name|keys.name|content.interface-name"}, {"node_name": "keys.node-name|content.node-name"}
        return _build_doc_mappings([
            ("cisco_cpu_usage_percent", "Cisco-IOS-XR-wdsysmon-fd-oper:system-monitoring/cpu-utilization", "rows[*].content.total-cpu-one-minute|rows[*].content.total-cpu-five-minute|rows[*].content.total-cpu-fifteen-minute|data_json[*].content.total-cpu-one-minute", "gauge", "percent", nd_pk),
            ("cisco_memory_usage_percent", "Cisco-IOS-XR-nto-misc-oper:memory-summary/nodes/node/summary", "rows[*].content.used-percent|rows[*].content.memory-used-percent|data_json[*].content.used-percent", "gauge", "percent", nd_pk),
            ("cisco_interface_in_octets", "Cisco-IOS-XR-infra-statsd-oper:infra-statistics/interfaces/interface/latest/generic-counters", "rows[*].content.bytes-received|rows[*].content.in-octets|data_json[*].content.bytes-received", "counter", "bytes", if_pk, 64),
            ("cisco_interface_out_octets", "Cisco-IOS-XR-infra-statsd-oper:infra-statistics/interfaces/interface/latest/generic-counters", "rows[*].content.bytes-sent|rows[*].content.out-octets|data_json[*].content.bytes-sent", "counter", "bytes", if_pk, 64),
            ("cisco_interface_in_errors", "Cisco-IOS-XR-infra-statsd-oper:infra-statistics/interfaces/interface/latest/generic-counters", "rows[*].content.input-errors|rows[*].content.in-errors|data_json[*].content.input-errors", "counter", "packets", if_pk, 64),
            ("cisco_interface_out_discards", "Cisco-IOS-XR-infra-statsd-oper:infra-statistics/interfaces/interface/latest/generic-counters", "rows[*].content.output-drops|rows[*].content.out-discards|data_json[*].content.output-drops", "counter", "packets", if_pk, 64),
            ("cisco_board_temperature_celsius", "Cisco-IOS-XR-envmon-oper:environmental-monitoring/racks/rack/slots/slot/modules/module/sensor-types/sensor-type/sensor-names/sensor-name", "rows[*].content.value-brief|rows[*].content.value-detailed.value|rows[*].content.current-reading|data_json[*].content.value-brief", "gauge", "celsius", {"sensor_name": "keys.name|keys.sensor-name|content.name"}),
        ], ev)
    ev = ["https://www.cisco.com/c/en/us/td/docs/ios-xml/ios/prog/configuration/179/b_179_programmability_cg/m_179_model_driven_telemetry.html", "Cisco IOS-XE Model-Driven Telemetry (MDT) gRPC Dial-out kvGPB/JSON 官方 YANG 路径规范"]
    if_pk = {"interface_name": "keys.name|content.name"}
    return _build_doc_mappings([
        ("cisco_cpu_usage_percent", "Cisco-IOS-XE-process-cpu-oper:cpu-usage/cpu-utilization", "rows[*].content.five-seconds|rows[*].content.one-minute|rows[*].content.cpu-utilization.five-seconds|data_json[*].content.five-seconds", "gauge", "percent", {"cpu_scope": "keys.cpu|keys.name"}),
        ("cisco_memory_usage_percent", "Cisco-IOS-XE-memory-oper:memory-statistics/memory-statistic", "rows[*].content.used-percent|rows[*].content.used-memory-percent|data_json[*].content.used-percent", "gauge", "percent", {"memory_pool": "keys.name|content.name"}),
        ("cisco_interface_in_octets", "Cisco-IOS-XE-interfaces-oper:interfaces/interface/statistics", "rows[*].content.in-octets|rows[*].content.statistics.in-octets|data_json[*].content.in-octets", "counter", "bytes", if_pk, 64),
        ("cisco_interface_out_octets", "Cisco-IOS-XE-interfaces-oper:interfaces/interface/statistics", "rows[*].content.out-octets|rows[*].content.statistics.out-octets|data_json[*].content.out-octets", "counter", "bytes", if_pk, 64),
        ("cisco_interface_in_errors", "Cisco-IOS-XE-interfaces-oper:interfaces/interface/statistics", "rows[*].content.in-errors|rows[*].content.statistics.in-errors|data_json[*].content.in-errors", "counter", "packets", if_pk, 64),
        ("cisco_interface_out_discards", "Cisco-IOS-XE-interfaces-oper:interfaces/interface/statistics", "rows[*].content.out-discards|rows[*].content.statistics.out-discards|data_json[*].content.out-discards", "counter", "packets", if_pk, 64),
        ("cisco_board_temperature_celsius", "Cisco-IOS-XE-environment-oper:environment-sensors/environment-sensor", "rows[*].content.current-reading|data_json[*].content.current-reading", "gauge", "celsius", {"sensor_name": "keys.name|content.name"}),
    ], ev)

_H3C_S6850_MODELS = "S6850, S6850-56HF, S6850-2C, S6820, S6825, S6825-54HT, S6825-54HF, S6860, S6860-54HF, S6861, S6861-54QF, S6890, S9820, S9825, S9825-64D, S9850, S9855, S9855-48CD8D, S9855-32D"
_H3C_V7_VERS = "7.1.x, CMW710, R24xx, R54xx, R63xx, R65xx, R66xx, R67xx, R68xx, R69xx"
_OFFICIAL_PROFILE_CATALOG = (
    ("70000000-0000-4000-8000-000000000001", "h3c_grpc_dialout_json_v2", "h3c", "switch", "S6800, S6805, S6812, S6813, S6820, S6825, S6850, S6860, S6861, S6890, S9820, S9825, S9850, S9855, S12500, S12508G-AF, S12516G-AF, S12508X-AF, S12516X-AF, S12508R", f"{_H3C_V7_VERS}, R6628Pxx-6W102", "h3c_grpc_dialout_json_v2", "json", ["https://www.h3c.com/cn/d_202504/2397915_30005_0.htm"]),
    ("70000000-0000-4000-8000-000000000002", "h3c_grpc_dialout_json_v3", "h3c", "switch", "S5135S, S5135S-24P4S-EI, S5135S-48T4S-EI-Q, S5135S-28P-EI, S5135S-52P-EI, S5130S, S5130S-28P-EI, S5130S-52P-EI, S5130S-28S-HI, S5130S-52S-HI, S5170, S5000-EI, S5024PV5-EI, S5048PV5-EI, MS4600, S5560X, S5560X-30C-EI, S5560X-54C-EI, S5560X-HI, S5570S, S5570S-28S-EI, S5570S-36F-EI, S5570S-54S-EI, S5590, S6520X, S6520X-HI[EI][SI], S6520-SI, S7500E, S7503E, S7506E, S7510E, S7500X-G, S7506X-G, S7510X-G, S10500, S10500X, S10508X, S10506X-G, S10512X-G", f"{_H3C_V7_VERS}, R68xx-6W102", "h3c_grpc_dialout_json_v3", "json+telemetry-header", ["https://www.h3c.com/cn/d_202602/2751840_30005_0.htm"]),
    ("70000000-0000-4000-8000-000000000003", "huawei_grpc_dialout_json", "huawei", "switch", "CloudEngine S3700, S5700, S5720, S5730, S5731, S5731-H, S5731-S, S5732, S5732-H, S5735, S5735-L, S5735-S, S5735-L-V2, S5735-S-V2, S5736, S5736-S, S5755, S5755-H, S6700, S6720, S6720-EI, S6730, S6730-S, S6730-H, S6730-H-V2, S6750, S6750-H, S6750-S, S7700, S7703, S7706, S7712, S8700, S8700-4, S8700-6, S8700-10, S9700, S12700, S12700E, S12700E-4, S12700E-8, S12700E-12, S16700, S16700-4, S16700-8, NetEngine AR600, AR6100, AR6200, AR6300, AR6700, NE40E, NE8000, USG6000, USG6000E, USG6500E, USG6600E, USG6700E, AirEngine 9700, AC6508, AC6805", "VRP, VRP8, V200R019, V200R020, V200R021, V200R022, V200R023, V300R022, V300R023, V300R024, V800R021, V800R022", "huawei_grpc_dialout_json", "json+gpb", ["https://e.huawei.com/en/documents/products/enterprise-network/16746037ed334a73ab8e8c5dc75b6c08", "https://info.support.huawei.com/info-finder/encyclopedia/zh/Telemetry.html"]),
    ("70000000-0000-4000-8000-000000000004", "h3c_grpc_dialout_json_v2_s6850_r6717", "h3c", "switch", _H3C_S6850_MODELS, "7.1.x, CMW710, R67xx, R68xx, R6717Pxx-6W101", "h3c_grpc_dialout_json_v2", "json", ["https://www.h3c.com/cn/d_202606/2861049_30005_0.htm"]),
    ("70000000-0000-4000-8000-000000000005", "h3c_grpc_dialout_json_v3_s6850_r6717", "h3c", "switch", _H3C_S6850_MODELS, "7.1.x, CMW710, R67xx, R68xx, R6717Pxx-6W101", "h3c_grpc_dialout_json_v3", "json+telemetry-header", ["https://www.h3c.com/cn/d_202606/2861049_30005_0.htm"]),
    ("70000000-0000-4000-8000-000000000006", "huawei_ce6800_v200r005c10_grpc_json", "huawei", "switch", "CE5800, CE5855, CE5881, CE6800, CE6820, CE6850, CE6855, CE6857, CE6860, CE6863, CE6863E, CE6865, CE6866, CE6870, CE6881, CE6881E, CE6885, CE8800, CE8850, CE8851, CE8855, CE8860, CE8861, CE8868, CE9800, CE9860, CE9865, CE9866, CE12800, CE12804, CE12808, CE12812, CE12816, CE16800, CE16804, CE16808, CE16816, XH16800, XH16800-8, XH16800-16", "VRP, VRP8, V200R005C10, V200R019, V200R020, V200R021, V200R022, V200R023, V300R022, V300R023, V300R024", "huawei_grpc_dialout_json", "json+gpb", ["https://e.huawei.com/cn/products/switches/data-center-switches/ce6800", "https://info.support.huawei.com/info-finder/encyclopedia/zh/Telemetry.html"]),
    ("70000000-0000-4000-8000-000000000007", "h3c_grpc_dialout_json_v2_campus_s5135s", "h3c", "switch", "S5135S, S5135S-24P4S-EI, S5135S-48T4S-EI-Q, S5135S-28P-EI, S5135S-52P-EI, S5135S-EI, S5130S, S5130S-28P-EI, S5130S-52P-EI, S5130S-28S-HI, S5130S-52S-HI, S5130S-EI, S5130S-HI, S5170, S5170-28S-EI, S5170-54S-EI, S5000-EI, S5024PV5-EI, S5048PV5-EI, MS4600, S5560X, S5560X-30C-EI, S5560X-54C-EI, S5560X-34S-HI, S5560X-54S-HI, S5560X-EI, S5560X-HI, S5570S, S5570S-28S-EI, S5570S-36F-EI, S5570S-54S-EI, S5570S-EI, S5590, S5590-28T4XC-EI, S5590-48T4XC-EI, S6520X, S6520X-26C-SI, S6520X-54XC-UPWR-SI, S6520X-30QC-EI, S6520X-54QC-EI, S6520X-30HF-HI, S6520X-54HF-HI, S6520X-EI, S6520X-SI, S6520X-HI, S7500E, S7503E, S7506E, S7510E, S7500X-G, S7506X-G, S7510X-G, S10500, S10500X, S10508X, S10506X-G, S10512X-G", _H3C_V7_VERS, "h3c_grpc_dialout_json_v2", "json", ["https://www.h3c.com/cn/Products_and_Solutions/InterConnect/Switches/Products/Campus_Network/"]),
    ("70000000-0000-4000-8000-000000000008", "h3c_grpc_dialout_json_v2_sec_wlan", "h3c", "security_wireless", "F1000, F1060, F1070, F1080, F1090, F5000, F5020, F5030, F5040, F5060, F5080, M9000, WX3500H, WX3510H, WX3520H, WX3540H, WX5500E, WX5510E, WX5540H, WX5540H-HCL, WX5560H, WX5580H, SR6600, SR6604, SR6608, CR16000, CR19000, MSR3600, MSR3610, MSR3620, MSR3640, MSR3660, MSR5600, MSR5660, MSR5680", _H3C_V7_VERS, "h3c_grpc_dialout_json_v2", "json", ["https://www.h3c.com/cn/d_202504/2397915_30005_0.htm"]),
    ("70000000-0000-4000-8000-000000000009", "huawei_v600_campus_grpc_json", "huawei", "switch", "CloudEngine S5700, S5731, S5731-H, S5731-S, S5732, S5732-H, S5735, S5735-L, S5735-S, S5735-L-V2, S5735-S-V2, S5736, S5736-S, S5755, S5755-H, S6700, S6730, S6730-S, S6730-H, S6730-H-V2, S6750, S6750-H, S6750-S, S7700, S8700, S8700-4, S8700-6, S8700-10, S12700E, S12700E-4, S12700E-8, S12700E-12, S16700, S16700-4, S16700-8", "V600, V600R021, V600R022, V600R023, V600R024, V600R024C10", "huawei_grpc_dialout_json", "json+gpb", ["https://info.support.huawei.com/info-finder/encyclopedia/zh/Telemetry.html", "https://support.huawei.com/enterprise/zh/doc/EDOC1100332908"]),
    ("70000000-0000-4000-8000-000000000010", "cisco_iosxe_mdt_grpc", "cisco", "switch", "Catalyst 9200, C9200, C9200L, Catalyst 9300, C9300, C9300L, C9350, Catalyst 9400, C9400, Catalyst 9500, C9500, C9550, Catalyst 9600, C9600, C9610, C3850, C3650, ASR1000, ASR1001, ASR1002, ISR4000, ISR4300, ISR4321, ISR4331, ISR4351, ISR4431, ISR4451, C8200, C8300, C8500", "IOS-XE, 16.12, 17.x, 17.3, 17.6, 17.9, 17.12, 17.15", "cisco_mdt_grpc_dialout", "kvgpb+json", ["https://www.cisco.com/c/en/us/td/docs/ios-xml/ios/prog/configuration/179/b_179_programmability_cg/m_179_model_driven_telemetry.html"]),
    ("70000000-0000-4000-8000-000000000011", "cisco_nxos_mdt_grpc", "cisco", "switch", "Nexus 3000, N3K, N3K-C3172, N3K-C3232, Nexus 9000, Nexus 9200, Nexus 9300, Nexus 9500, N9K, N9K-C93180, N9K-C9364, N9K-C9336, N9K-C9504, N9K-C9508", "NX-OS, 9.3, 10.x, 10.2, 10.3, 10.4", "cisco_mdt_grpc_dialout", "kvgpb+json", ["https://www.cisco.com/c/en/us/td/docs/dcn/nx-os/nexus9000/104x/programmability/cisco-nexus-9000-series-nx-os-programmability-guide-104x/m-telemetry.html"]),
    ("70000000-0000-4000-8000-000000000012", "cisco_iosxr_mdt_grpc", "cisco", "router", "NCS500, NCS540, NCS560, NCS5000, NCS5500, NCS55A1, NCS55A2, ASR9000, ASR9001, ASR9006, ASR9010, ASR9900, Cisco 8000, 8100, 8200, 8800, XRv9000", "IOS-XR, 6.5, 7.x, 7.3, 7.5, 7.7, 7.9, 7.11, 24.x", "cisco_mdt_grpc_dialout", "kvgpb+json", ["https://www.cisco.com/c/en/us/td/docs/iosxr/asr9000/telemetry/b-telemetry-cg-asr9000-79x.html"]),
)
_VENDOR_MAPPING_BUILDERS = {"huawei": _official_huawei_mappings, "h3c": _official_h3c_mappings, "cisco": _official_cisco_mappings}

def _ensure_official_starter_templates(conn, tenant_id: str = DEFAULT_TENANT_ID) -> None:
    """Seed vendor/model scopes and official PUBLISHED starter templates once per (database, tenant)."""
    tenant = str(tenant_id or DEFAULT_TENANT_ID)
    cache_key = (_db_seed_identity(conn), tenant)
    with _SEEDED_LOCK:
        if cache_key in _SEEDED_TENANTS:
            return
    now = _now()
    conn.execute_values_batch(
        f"INSERT INTO telemetry_protocol_profiles ({_PROFILE_COLS}) VALUES %s ON CONFLICT (id) DO UPDATE SET "
        "profile_key = EXCLUDED.profile_key, model_scope = EXCLUDED.model_scope, version_scope = EXCLUDED.version_scope, "
        "adapter_key = EXCLUDED.adapter_key, encoding = EXCLUDED.encoding, auth_mode = EXCLUDED.auth_mode, "
        "min_interval_seconds = EXCLUDED.min_interval_seconds, official_sources = EXCLUDED.official_sources, updated_at = EXCLUDED.updated_at",
        [(pid, pk, v, pl, ms, vs, ad, enc, "device_configured", "", 5, json.dumps(src, ensure_ascii=False), "DOCUMENTED", True, now, now)
         for pid, pk, v, pl, ms, vs, ad, enc, src in _OFFICIAL_PROFILE_CATALOG],
    )
    profiles = [_dict(r) for r in conn.execute(f"SELECT {_PROFILE_COLS} FROM telemetry_protocol_profiles").fetchall()]
    if not profiles:
        return
    tpl_vals = []
    for p in profiles:
        builder = _VENDOR_MAPPING_BUILDERS.get(str(p.get("vendor") or "").casefold())
        if not builder:
            continue
        pkey = str(p.get("profile_key") or "")
        tkey = f"{pkey}_official_standard"
        tid = str(uuid.uuid5(uuid.NAMESPACE_URL, f"nexora:telemetry:{tenant}:{tkey}:1"))
        tpl_vals.append((tid, tenant, str(p.get("id") or ""), tkey, 1, json.dumps(builder(pkey), ensure_ascii=False), 128, max(10, int(p.get("min_interval_seconds") or 10)), "PUBLISHED", now, now))
    if tpl_vals:
        conn.execute_values_batch(
            f"INSERT INTO telemetry_subscription_templates ({_TEMPLATE_COLS}) VALUES %s "
            "ON CONFLICT (tenant_id, template_key, version) DO UPDATE SET "
            "metric_mappings = EXCLUDED.metric_mappings, estimated_series = EXCLUDED.estimated_series, status = 'PUBLISHED', updated_at = EXCLUDED.updated_at",
            tpl_vals,
        )
    conn.commit()
    with _SEEDED_LOCK:
        if len(_SEEDED_TENANTS) >= _SEEDED_TENANTS_MAXSIZE:
            _SEEDED_TENANTS.clear()
        _SEEDED_TENANTS.add((_db_seed_identity(conn), tenant))

def list_profiles() -> dict[str, Any]:
    with _pg_conn() as conn:
        _ensure_official_starter_templates(conn, DEFAULT_TENANT_ID)
        paths_by_profile: dict[str, list[dict[str, Any]]] = {}
        seen_by_profile: dict[str, set[tuple[str, str]]] = {}
        for row in conn.execute("SELECT profile_id, metric_mappings FROM telemetry_subscription_templates WHERE status = 'PUBLISHED'").fetchall():
            tpl = _dict(row)
            pid = str(tpl.get("profile_id") or "")
            seen = seen_by_profile.setdefault(pid, set())
            for m in _json_value(tpl.get("metric_mappings"), []):
                if not isinstance(m, dict):
                    continue
                spath, mkey = str(m.get("source_path") or "").strip(), str(m.get("metric_key") or "").strip()
                if not spath or (spath, mkey) in seen:
                    continue
                seen.add((spath, mkey))
                ev = m.get("evidence") or []
                paths_by_profile.setdefault(pid, []).append({
                    "path": spath, "metric_key": mkey,
                    "validation_status": str(m.get("support_status") or "DOCUMENTED"),
                    "evidence": ev[0] if isinstance(ev, list) and ev else "",
                })
        rows = conn.execute(f"SELECT {_PROFILE_COLS} FROM telemetry_protocol_profiles ORDER BY vendor, model_scope, version_scope, profile_key").fetchall()
        items = []
        for row in rows:
            item = _dict(row)
            item["official_sources"] = _json_value(item.get("official_sources"), [])
            item["paths"] = paths_by_profile.get(str(item.get("id") or ""), [])
            items.append(item)
        return {"items": items, "total": len(items), "page": 1, "page_size": max(1, len(items))}

def _load_template(conn, template_id: str, tenant: str | None, *, for_update: bool = False) -> dict[str, Any]:
    q = f"SELECT {_TEMPLATE_COLS} FROM telemetry_subscription_templates WHERE id = ?{' AND tenant_id = ?' if tenant else ''}{' FOR UPDATE' if for_update else ''}"
    row = conn.execute(q, (template_id, tenant) if tenant else (template_id,)).fetchone()
    if not row:
        raise TelemetryServiceError("TELEMETRY_TEMPLATE_NOT_FOUND", "Telemetry template not found", 404)
    return _dict(row)

def list_templates(user: dict[str, Any], page: int = 1, page_size: int = 50) -> dict[str, Any]:
    page, page_size = _page_args(page, page_size)
    tenant = tenant_scope_for_user(user)
    with _pg_conn() as conn:
        _ensure_official_starter_templates(conn, str(tenant or DEFAULT_TENANT_ID))
        clause, params = ("tenant_id = ?", (tenant,)) if tenant else ("1 = 1", ())
        total = int(conn.execute(f"SELECT COUNT(*) FROM telemetry_subscription_templates WHERE {clause}", params).fetchone()[0])
        rows = conn.execute(f"SELECT {_TEMPLATE_COLS} FROM telemetry_subscription_templates WHERE {clause} ORDER BY template_key, version DESC LIMIT ? OFFSET ?", (*params, page_size, (page - 1) * page_size)).fetchall()
        items = [{**item, "metric_mappings": _json_value(item.get("metric_mappings"), [])} for item in (_dict(r) for r in rows)]
        return {"items": items, "total": total, "page": page, "page_size": page_size}

def create_template(payload: Any, user: dict[str, Any]) -> dict[str, Any]:
    tenant = str(tenant_scope_for_user(user) or DEFAULT_TENANT_ID)
    mappings = _validate_template_mappings(payload.metric_mappings)
    with _pg_conn() as conn:
        profile = _profile(conn, payload.profile_id)
        if str(profile.get("support_status") or "").upper() in {"UNKNOWN", "UNSUPPORTED"}:
            raise TelemetryServiceError("TELEMETRY_PROFILE_UNSUPPORTED", "Protocol documentation must be reviewed before creating a template")
        if profile.get("is_system") is False:
            raise TelemetryServiceError("TELEMETRY_PROFILE_UNSUPPORTED", "User-created profiles are not supported")
        template_id, now = str(uuid.uuid4()), _now()
        try:
            conn.execute(
                f"INSERT INTO telemetry_subscription_templates ({_TEMPLATE_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (template_id, tenant, payload.profile_id, payload.template_key.strip(), payload.version,
                 json.dumps(mappings, ensure_ascii=False), int(payload.estimated_series), int(payload.default_interval_seconds), "DRAFT", now, now),
            )
        except Exception as exc:
            conn.rollback()
            if "unique" in str(exc).casefold() or "duplicate" in str(exc).casefold():
                raise TelemetryServiceError("TELEMETRY_TEMPLATE_CONFLICT", "Template key and version already exist", 409) from exc
            raise
        conn.commit()
        _audit_control_action(user, "TELEMETRY_TEMPLATE_CREATED", "Telemetry template draft created", "telemetry_template", template_id,
                              {"profile_id": payload.profile_id, "template_key": payload.template_key, "version": payload.version})
        return get_template(template_id, user)

def update_template_draft(template_id: str, payload: Any, user: dict[str, Any]) -> dict[str, Any]:
    tenant = tenant_scope_for_user(user)
    with _pg_conn(transactional=True) as conn:
        current = _load_template(conn, template_id, tenant, for_update=True)
        if str(current.get("status") or "").upper() != "DRAFT":
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_IMMUTABLE", "Published template versions are immutable", 409)
        mappings = _validate_template_mappings(payload.metric_mappings) if payload.metric_mappings is not None else _json_value(current.get("metric_mappings"), [])
        estimated = int(payload.estimated_series if payload.estimated_series is not None else current.get("estimated_series") or 0)
        interval = int(payload.default_interval_seconds if payload.default_interval_seconds is not None else current.get("default_interval_seconds") or 0)
        if estimated < 0 or interval <= 0:
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "Template series estimate or interval is invalid")
        if payload.status not in (None, "DRAFT"):
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_IMMUTABLE", "Use the publish action to publish a template", 409)
        conn.execute(
            "UPDATE telemetry_subscription_templates SET metric_mappings = ?, estimated_series = ?, default_interval_seconds = ?, updated_at = ? WHERE id = ? AND tenant_id = ?",
            (json.dumps(mappings, ensure_ascii=False), estimated, interval, _now(), template_id, current["tenant_id"]),
        )
        conn.commit()
        _audit_control_action(user, "TELEMETRY_TEMPLATE_UPDATED", "Telemetry template draft updated", "telemetry_template", template_id,
                              {"template_key": current.get("template_key"), "version": current.get("version")})
        return get_template(template_id, user)

def publish_template(template_id: str, user: dict[str, Any]) -> dict[str, Any]:
    tenant = tenant_scope_for_user(user)
    with _pg_conn(transactional=True) as conn:
        current = _load_template(conn, template_id, tenant, for_update=True)
        if str(current.get("status") or "").upper() != "DRAFT":
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_IMMUTABLE", "Only a draft template can be published", 409)
        mappings = _validate_template_mappings(_json_value(current.get("metric_mappings"), []))
        if not mappings:
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "At least one metric mapping is required")
        if any(item.get("support_status") in {"UNKNOWN", "UNSUPPORTED"} or not item.get("evidence") for item in mappings):
            raise TelemetryServiceError("TELEMETRY_PATH_UNVERIFIED", "Every published metric mapping requires evidence and a documented support state")
        conn.execute("UPDATE telemetry_subscription_templates SET status = 'PUBLISHED', updated_at = ? WHERE id = ? AND tenant_id = ?", (_now(), template_id, current["tenant_id"]))
        conn.commit()
        _audit_control_action(user, "TELEMETRY_TEMPLATE_PUBLISHED", "Telemetry template published", "telemetry_template", template_id,
                              {"template_key": current.get("template_key"), "version": current.get("version")})
        return get_template(template_id, user)

def get_template(template_id: str, user: dict[str, Any]) -> dict[str, Any]:
    with _pg_conn() as conn:
        item = _load_template(conn, template_id, tenant_scope_for_user(user))
        item["metric_mappings"] = _json_value(item.get("metric_mappings"), [])
        return item

def _tls_profile_public(row: dict[str, Any]) -> dict[str, Any]:
    """Return metadata needed by operators without disclosing secret-store paths."""
    return {k: row[k] for k in _TLS_PUB_KEYS if k in row}

def create_tls_profile(payload: Any, user: dict[str, Any]) -> dict[str, Any]:
    refs = tuple(str(getattr(payload, f) or "").strip() for f in ("ca_certificate_ref", "client_certificate_ref", "encrypted_private_key_ref"))
    fp = re.sub(r"[:\s]", "", str(payload.fingerprint or "")).lower()
    if not all(refs) or any("-----BEGIN" in v.upper() for v in refs):
        raise TelemetryServiceError("TELEMETRY_TLS_INVALID", "TLS certificates and private keys must be configured as secret-store references")
    if not re.fullmatch(r"[0-9a-f]{64}", fp):
        raise TelemetryServiceError("TELEMETRY_TLS_INVALID", "Client certificate fingerprint must be a 64-character SHA-256 value")
    tenant = str(tenant_scope_for_user(user) or DEFAULT_TENANT_ID)
    with _pg_conn() as conn:
        pid, now = str(uuid.uuid4()), _now()
        conn.execute(
            "INSERT INTO telemetry_tls_profiles (id, tenant_id, name, ca_certificate_ref, client_certificate_ref, encrypted_private_key_ref, fingerprint, valid_from, valid_until, version, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (pid, tenant, payload.name.strip(), *refs, fp, payload.valid_from, payload.valid_until, payload.version, payload.status, now, now),
        )
        conn.commit()
        _audit_control_action(user, "TELEMETRY_TLS_PROFILE_CREATED", "Telemetry TLS reference created", "telemetry_tls_profile", pid, {"name": payload.name, "version": payload.version})
        row = conn.execute(f"SELECT {_TLS_PUB_COLS} FROM telemetry_tls_profiles WHERE id = ? AND tenant_id = ?", (pid, tenant)).fetchone()
        return _tls_profile_public(_dict(row))

def list_tls_profiles(user: dict[str, Any]) -> dict[str, Any]:
    tenant = tenant_scope_for_user(user)
    with _pg_conn() as conn:
        q = f"SELECT {_TLS_PUB_COLS} FROM telemetry_tls_profiles{' WHERE tenant_id = ?' if tenant else ''} ORDER BY name"
        rows = conn.execute(q, (tenant,) if tenant else ()).fetchall()
        return {"items": [_tls_profile_public(_dict(r)) for r in rows]}

def _validate_device_config_inputs(conn, device_id: str, payload: Any, user: dict[str, Any], *, lock_device: bool = False, strict_upsert: bool = False) -> tuple[dict[str, Any], dict[str, Any], str, list[str], str | None]:
    device = _load_device(conn, device_id, user, "update")
    if lock_device:
        conn.execute("SELECT id FROM devices WHERE id = ? FOR UPDATE", (device_id,)).fetchone()
    profile = _profile(conn, payload.profile_id)
    match_state = _validate_profile_known_scope(profile, device, draft=not bool(payload.enabled))
    if strict_upsert and str(profile.get("support_status") or "").upper() in {"UNKNOWN", "UNSUPPORTED"}:
        raise TelemetryServiceError("TELEMETRY_PROFILE_UNSUPPORTED", "Protocol profile is not documented for this device family")
    _require_telemetry_collector(conn, payload.collector_id)
    if bool(payload.enabled):
        _validate_profile_device(profile, device)
        _require_collector_endpoint()
    if strict_upsert and payload.credential_id and not conn.execute("SELECT id FROM credentials WHERE id = ?", (payload.credential_id,)).fetchone():
        raise TelemetryServiceError("TELEMETRY_CREDENTIAL_NOT_FOUND", "Credential reference does not exist", 404)
    if payload.tls_profile_id:
        tls = _dict(conn.execute("SELECT status, fingerprint FROM telemetry_tls_profiles WHERE id = ? AND tenant_id = ?", (payload.tls_profile_id, device["tenant_id"])).fetchone())
        if not tls or str(tls.get("status") or "").upper() != "ACTIVE":
            raise TelemetryServiceError("TELEMETRY_TLS_INVALID", "An active TLS profile for this tenant is required" if strict_upsert else "Active TLS credentials and peer fingerprint are required")
        if not str(tls.get("fingerprint") or "").strip():
            raise TelemetryServiceError("TELEMETRY_TLS_INVALID", "TLS profile must contain the expected client certificate fingerprint" if strict_upsert else "Active TLS credentials and peer fingerprint are required")
    allowed = _validate_allowed_sources(list(payload.allowed_sources or []))
    src_addr = _normalize_device_source_address(getattr(payload, "device_source_address", None))
    if profile.get("auth_mode") in {"tls_pki", "device_configured"} and not allowed:
        raise TelemetryServiceError("TELEMETRY_SOURCE_INVALID", "TLS-authenticated sources also require an explicit device source IP allowlist" if strict_upsert else "TLS or IP-allowlisted Telemetry sources require at least one allowed source IP")
    return device, profile, match_state, allowed, src_addr

def validate_device_config(device_id: str, payload: Any, user: dict[str, Any]) -> dict[str, Any]:
    with _pg_conn() as conn:
        device, profile, match_state, allowed, src_addr = _validate_device_config_inputs(conn, device_id, payload, user)
        id_fields = _profile_identification_fields(profile, device)
        return {
            "valid": True, "device_id": device_id, "profile_id": profile["id"], "support_status": profile["support_status"],
            "estimated_series": 0, "estimated_samples_per_second": 0, "allowed_source_count": len(allowed),
            "ready_to_collect": False, "state": "AWAITING_DEVICE", "profile_match_state": match_state,
            "profile_match_fields": id_fields, "version_confirmation_required": "version" in id_fields,
            "profile_match_message": _profile_match_message(match_state), "device_source_address": src_addr, **_collector_endpoint(),
        }

def get_device_config(device_id: str, user: dict[str, Any]) -> dict[str, Any] | None:
    with _pg_conn() as conn:
        device = _load_device(conn, device_id, user, "view")
        row = conn.execute(f"SELECT {_CONFIG_COLS} FROM telemetry_device_configs WHERE device_id = ? AND tenant_id = ?", (device_id, device["tenant_id"])).fetchone()
        if not row:
            return None
        item = _dict(row)
        item.update(allowed_sources=_json_value(item.get("allowed_sources"), []), asset_tag=device.get("asset_tag"), hostname=device.get("hostname"))
        try:
            profile = _profile(conn, str(item.get("profile_id") or ""))
            item["profile_match_state"] = _validate_profile_known_scope(profile, device)
            item["profile_match_fields"] = _profile_identification_fields(profile, device)
        except TelemetryServiceError:
            item["profile_match_state"], item["profile_match_fields"] = "MISMATCH", []
        item["version_confirmation_required"] = "version" in item["profile_match_fields"]
        item["profile_match_message"] = _profile_match_message(item["profile_match_state"], for_get=True)
        return item

def _next_desired_version(conn, collector_id: str) -> int:
    return int(conn.execute("SELECT COALESCE(MAX(desired_version), 0) FROM telemetry_config_jobs WHERE collector_id = ?", (collector_id,)).fetchone()[0] or 0) + 1

def _enqueue_publish_job(conn, tenant_id: str, collector_id: str, action: str, idem_key: str, now: str, *, device_config_id: str | None = None, subscription_id: str | None = None) -> dict[str, Any]:
    desired_version, job_id = _next_desired_version(conn, collector_id), str(uuid.uuid4())
    conn.execute(
        "INSERT INTO telemetry_config_jobs (id, tenant_id, collector_id, device_config_id, subscription_id, action, desired_version, idempotency_key, state, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'QUEUED', ?, ?)",
        (job_id, tenant_id, collector_id, device_config_id, subscription_id, action, desired_version, idem_key, now, now),
    )
    return {"job_id": job_id, "desired_version": desired_version, "state": "QUEUED"}

def upsert_device_config(device_id: str, payload: Any, user: dict[str, Any]) -> dict[str, Any]:
    with _pg_conn(transactional=True) as conn:
        device, _profile_obj, match_state, allowed, src_addr = _validate_device_config_inputs(conn, device_id, payload, user, lock_device=True, strict_upsert=True)
        tenant_id, now = device["tenant_id"], _now()
        existing = conn.execute(f"SELECT {_CONFIG_COLS} FROM telemetry_device_configs WHERE device_id = ? AND tenant_id = ? FOR UPDATE", (device_id, tenant_id)).fetchone()
        had_enabled_subs = bool(existing and conn.execute("SELECT 1 FROM telemetry_subscriptions WHERE config_id = ? AND tenant_id = ? AND desired_enabled = TRUE LIMIT 1", (str(_dict(existing).get("id") or ""), tenant_id)).fetchone())
        if existing:
            current = _dict(existing)
            if int(payload.revision) != int(current.get("revision") or 1):
                raise TelemetryServiceError("TELEMETRY_CONFIG_CONFLICT", "Device Telemetry configuration changed; reload before saving", 409)
            config_id, revision = str(current["id"]), int(current.get("revision") or 1) + 1
            conn.execute(
                "UPDATE telemetry_device_configs SET collector_id = ?, profile_id = ?, credential_id = ?, tls_profile_id = ?, device_source_address = ?, allowed_sources = ?, enabled = ?, revision = ?, updated_at = ? WHERE id = ? AND tenant_id = ?",
                (payload.collector_id, payload.profile_id, payload.credential_id, payload.tls_profile_id, src_addr, json.dumps(allowed), bool(payload.enabled), revision, now, config_id, tenant_id),
            )
        else:
            if int(payload.revision) != 1:
                raise TelemetryServiceError("TELEMETRY_CONFIG_CONFLICT", "New device configuration must start at revision 1", 409)
            config_id, revision = str(uuid.uuid4()), 1
            conn.execute(
                f"INSERT INTO telemetry_device_configs ({_CONFIG_COLS}) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (config_id, tenant_id, device["asset_id"], device_id, payload.collector_id, payload.profile_id, payload.credential_id, payload.tls_profile_id, src_addr, json.dumps(allowed), bool(payload.enabled), revision, now, now),
            )
        if not bool(payload.enabled):
            conn.execute("UPDATE telemetry_subscriptions SET desired_enabled = FALSE, revision = revision + 1, updated_at = ? WHERE config_id = ? AND tenant_id = ?", (now, config_id, tenant_id))
            conn.execute("UPDATE telemetry_subscription_runtime r SET connection_state = 'DISABLED', data_state = 'STALE', updated_at = ? FROM telemetry_subscriptions s WHERE s.id = r.subscription_id AND s.config_id = ? AND r.tenant_id = ?", (now, config_id, tenant_id))
        publish_job = None
        if had_enabled_subs:
            _require_telemetry_collector(conn, payload.collector_id, lock=True)
            publish_job = _enqueue_publish_job(conn, tenant_id, payload.collector_id, "PUBLISH", f"deviceconfig:{config_id}:{revision}:publish", now, device_config_id=config_id)
        conn.commit()
        _audit_control_action(user, "TELEMETRY_DEVICE_CONFIGURED", "Telemetry device configuration saved", "device", device_id,
                              {"collector_id": payload.collector_id, "profile_id": payload.profile_id, "enabled": bool(payload.enabled), "publish_job_id": (publish_job or {}).get("job_id")})
        result = get_device_config(device_id, user) or {}
        result["profile_match_state"] = match_state
        if publish_job:
            result["publish_job"] = publish_job
        return result

def create_subscription(device_id: str, payload: Any, user: dict[str, Any], *, reuse_identical: bool = False) -> dict[str, Any]:
    with _pg_conn(transactional=True) as conn:
        device = _load_device(conn, device_id, user, "update")
        config = conn.execute(f"SELECT {_CONFIG_COLS} FROM telemetry_device_configs WHERE device_id = ? AND tenant_id = ? FOR UPDATE", (device_id, device["tenant_id"])).fetchone()
        if not config:
            raise TelemetryServiceError("TELEMETRY_CONFIG_NOT_FOUND", "Save device Telemetry settings before adding subscriptions", 409)
        cfg = _dict(config)
        sub_name = payload.name.strip()
        existing_row = conn.execute(f"SELECT {_SUB_COLS} FROM telemetry_subscriptions WHERE config_id = ? AND tenant_id = ? AND name = ? AND deleted_at IS NULL FOR UPDATE", (cfg["id"], device["tenant_id"], sub_name)).fetchone()
        if existing_row:
            ex = _dict(existing_row)
            if reuse_identical and str(ex.get("template_id")) == str(payload.template_id) and int(ex.get("template_version") or 0) == int(payload.template_version) and int(ex.get("interval_seconds") or 0) == int(payload.interval_seconds) and set(_json_value(ex.get("path_filters"), [])) == set(payload.path_filters or []):
                conn.commit()
                return _subscription_by_id(str(ex["id"]), user)
            raise TelemetryServiceError("TELEMETRY_SUBSCRIPTION_EXISTS", "A subscription with this name already exists on the device", 409)
        tpl_row = conn.execute(f"SELECT {_TEMPLATE_COLS} FROM telemetry_subscription_templates WHERE id = ? AND tenant_id = ? AND version = ?", (payload.template_id, device["tenant_id"], payload.template_version)).fetchone()
        if not tpl_row:
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_NOT_FOUND", "Published subscription template version not found", 404)
        tpl = _dict(tpl_row)
        if str(tpl.get("status") or "").upper() != "PUBLISHED":
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_NOT_PUBLISHED", "Only a published template can be assigned", 409)
        if str(tpl.get("profile_id")) != str(cfg.get("profile_id")):
            raise TelemetryServiceError("TELEMETRY_PROFILE_UNSUPPORTED", "Template profile does not match the device configuration")
        profile = _profile(conn, str(cfg["profile_id"]))
        _validate_profile_vendor(profile, device)
        mappings = _validate_template_mappings(_json_value(tpl.get("metric_mappings"), []))
        interval = int(payload.interval_seconds)
        min_intervals = [v for v in [profile.get("min_interval_seconds"), *(int(m["min_interval_seconds"]) for m in mappings if m.get("min_interval_seconds"))] if v is not None]
        if min_intervals and interval < max(min_intervals):
            raise TelemetryServiceError("TELEMETRY_INTERVAL_TOO_SHORT", "Interval is shorter than the documented minimum for this profile or metric")
        if interval < 5:
            raise TelemetryServiceError("TELEMETRY_INTERVAL_TOO_SHORT", "Initial collection interval must be at least five seconds")
        from collectors.telemetry.normalizer import mapping_allowed_by_path_filters
        paths = [str(item) for item in (payload.path_filters or [])]
        if any(not any(isinstance(m, dict) and mapping_allowed_by_path_filters(m, [p]) for m in mappings) for p in paths):
            raise TelemetryServiceError("TELEMETRY_PATH_UNVERIFIED", "Subscription includes a path absent from its template")
        est_series = int(tpl.get("estimated_series") or 0)
        if est_series <= 0:
            raise TelemetryServiceError("TELEMETRY_TEMPLATE_INVALID", "Template must declare a positive estimated series count")
        sub_id, now = str(uuid.uuid4()), _now()
        conn.execute(
            "INSERT INTO telemetry_subscriptions (id, tenant_id, config_id, name, template_id, template_version, interval_seconds, path_filters, reserved_series, reserved_sample_rate, desired_enabled, revision, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, FALSE, 1, ?, ?)",
            (sub_id, device["tenant_id"], cfg["id"], sub_name, payload.template_id, payload.template_version, interval, json.dumps(paths, ensure_ascii=False), est_series, est_series / interval, now, now),
        )
        conn.execute("INSERT INTO telemetry_subscription_runtime (subscription_id, tenant_id, connection_state, data_state, updated_at) VALUES (?, ?, 'DISABLED', 'NO_DATA', ?)", (sub_id, device["tenant_id"], now))
        conn.commit()
        _audit_control_action(user, "TELEMETRY_SUBSCRIPTION_CREATED", "Telemetry subscription created", "telemetry_subscription", sub_id, {"device_id": device_id, "template_id": payload.template_id, "interval_seconds": interval})
        return _subscription_by_id(sub_id, user)

def _subscription_by_id(subscription_id: str, user: dict[str, Any]) -> dict[str, Any]:
    res = list_subscriptions(user, page=1, page_size=1, subscription_id=subscription_id)
    if not res["items"]:
        raise TelemetryServiceError("TELEMETRY_SUBSCRIPTION_NOT_FOUND", "Telemetry subscription not found", 404)
    return res["items"][0]

def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")

_LATEST_JOB_STATE_SQL = "UPPER(COALESCE((SELECT j.state FROM telemetry_config_jobs j WHERE j.subscription_id = s.id OR j.device_config_id = c.id ORDER BY j.created_at DESC LIMIT 1), ''))"
_SUB_PREDICATES = {
    "connected": "(s.desired_enabled = TRUE AND UPPER(COALESCE(r.connection_state, 'DISABLED')) = 'CONNECTED')",
    "awaiting": "(s.desired_enabled = TRUE AND UPPER(COALESCE(r.connection_state, 'AWAITING_DEVICE')) IN ('AWAITING_DEVICE', 'CONNECTING'))",
    "disabled": "(s.desired_enabled = FALSE OR UPPER(COALESCE(r.connection_state, 'DISABLED')) = 'DISABLED')",
    "failed": f"(UPPER(COALESCE(r.connection_state, '')) = 'ERROR' OR UPPER(COALESCE(r.data_state, '')) = 'INVALID' OR COALESCE(r.error_code, '') <> '' OR {_LATEST_JOB_STATE_SQL} = 'FAILED')",
}
_SUB_BASE_JOINS = (
    "FROM telemetry_subscriptions s JOIN telemetry_device_configs c ON c.id = s.config_id AND c.tenant_id = s.tenant_id "
    "JOIN devices d ON d.id = c.device_id JOIN physical_assets pa ON pa.id = c.asset_id JOIN telemetry_collectors co ON co.id = c.collector_id "
    "JOIN telemetry_protocol_profiles p ON p.id = c.profile_id JOIN telemetry_subscription_templates t ON t.id = s.template_id AND t.tenant_id = s.tenant_id AND t.version = s.template_version "
    "LEFT JOIN telemetry_subscription_runtime r ON r.subscription_id = s.id"
)
_PUBLISH_STATE_MAP = {"SUCCEEDED": "APPLIED", "RUNNING": "PUBLISHING", "QUEUED": "QUEUED", "FAILED": "FAILED"}

def list_subscriptions(user: dict[str, Any], page: int = 1, page_size: int = 20, subscription_id: str | None = None, q: str | None = None, state: str | None = None) -> dict[str, Any]:
    page, page_size = _page_args(page, page_size)
    with _pg_conn() as conn:
        where, scope_params = _scope_where(conn, user, "view")
        base_clauses, base_values = [where, "s.deleted_at IS NULL"], list(scope_params)
        if tenant := tenant_scope_for_user(user):
            base_clauses.append("s.tenant_id = ?")
            base_values.append(tenant)
        if subscription_id:
            base_clauses.append("s.id = ?")
            base_values.append(subscription_id)
        sum_row = _dict(conn.execute(
            f"SELECT COUNT(*) AS total, COALESCE(SUM(CASE WHEN s.desired_enabled = TRUE THEN 1 ELSE 0 END), 0) AS enabled, "
            f"COALESCE(SUM(CASE WHEN {_SUB_PREDICATES['connected']} THEN 1 ELSE 0 END), 0) AS connected, "
            f"COALESCE(SUM(CASE WHEN {_SUB_PREDICATES['awaiting']} THEN 1 ELSE 0 END), 0) AS awaiting, "
            f"COALESCE(SUM(CASE WHEN {_SUB_PREDICATES['disabled']} THEN 1 ELSE 0 END), 0) AS disabled, "
            f"COALESCE(SUM(CASE WHEN {_SUB_PREDICATES['failed']} THEN 1 ELSE 0 END), 0) AS failed "
            f"{_SUB_BASE_JOINS} WHERE {' AND '.join(base_clauses)}",
            tuple(base_values),
        ).fetchone())
        summary = {k: int(sum_row.get(k) or 0) for k in ("total", "enabled", "connected", "awaiting", "disabled", "failed")}
        f_clauses, f_values = list(base_clauses), list(base_values)
        if search_text := str(q or "").strip():
            like_pat = f"%{_escape_like(search_text.casefold())}%"
            cols = ("s.name", "d.hostname", "pa.asset_tag", "p.profile_key", "t.template_key", "d.vendor", "d.ip_address")
            f_clauses.append("(" + " OR ".join(f"LOWER(COALESCE({c}, '')) LIKE ? ESCAPE '\\'" for c in cols) + ")")
            f_values.extend([like_pat] * len(cols))
        if pred := _SUB_PREDICATES.get(str(state or "").strip().casefold()):
            f_clauses.append(pred)
        clause = " AND ".join(f_clauses)
        total = int(conn.execute(f"SELECT COUNT(*) {_SUB_BASE_JOINS} WHERE {clause}", tuple(f_values)).fetchone()[0])
        rows = conn.execute(
            f"SELECT {_SUB_S_COLS}, d.id AS device_id, d.hostname AS device_name, pa.asset_tag, c.collector_id, co.name AS collector_name, "
            f"c.profile_id, p.profile_key AS profile_name, t.template_key AS template_name, r.connection_state, r.data_state, r.applied_version, "
            f"r.last_received_at, r.last_valid_at, r.active_series, r.sample_rate AS samples_per_second, r.clock_skew_ms, r.error_code, r.updated_at AS runtime_updated_at, "
            f"(SELECT j.state FROM telemetry_config_jobs j WHERE j.subscription_id = s.id OR j.device_config_id = c.id ORDER BY j.created_at DESC LIMIT 1) AS publish_state, "
            f"(SELECT MAX(j.desired_version) FROM telemetry_config_jobs j WHERE j.subscription_id = s.id OR j.device_config_id = c.id) AS desired_version "
            f"{_SUB_BASE_JOINS} WHERE {clause} ORDER BY s.updated_at DESC, s.id LIMIT ? OFFSET ?",
            (*f_values, page_size, (page - 1) * page_size),
        ).fetchall()
        items = []
        for raw in rows:
            row = _dict(raw)
            err_code = row.pop("error_code", "") or ""
            applied_v = row.pop("applied_version", None)
            row["runtime"] = {
                "publish_state": _PUBLISH_STATE_MAP.get(str(row.pop("publish_state", "") or "").upper(), "APPLIED" if row.get("desired_enabled") else "DRAFT"),
                "connection_state": row.pop("connection_state", None) or "DISABLED",
                "data_state": row.pop("data_state", None) or "NO_DATA",
                "desired_version": row.pop("desired_version", None), "applied_version": applied_v, "published_version": applied_v,
                "last_received_at": row.pop("last_received_at", None), "last_valid_at": row.pop("last_valid_at", None),
                "active_series": int(row.pop("active_series", 0) or 0),
                "samples_per_second": float(row.pop("samples_per_second", 0) or 0),
                "clock_skew_ms": row.pop("clock_skew_ms", None),
                "error": {"code": err_code, "message": "Telemetry receiver reported an error"} if err_code else None,
                "updated_at": row.pop("runtime_updated_at", None),
            }
            items.append(row)
        return {"items": items, "total": total, "page": page, "page_size": page_size, "summary": summary}

def subscription_status(subscription_id: str, user: dict[str, Any]) -> dict[str, Any]:
    return _subscription_by_id(subscription_id, user).get("runtime") or {}

def _capacity(conn, collector_id: str, user: dict[str, Any]) -> dict[str, Any]:  # noqa: ARG001
    collector = _require_telemetry_collector(conn, collector_id)
    data = _dict(conn.execute(
        "SELECT COUNT(DISTINCT c.device_id) AS devices, COUNT(DISTINCT CASE WHEN rt.connection_state = 'CONNECTED' THEN c.device_id END) AS observed_devices, "
        "COALESCE(SUM(s.reserved_series), 0) AS series, COALESCE(SUM(s.reserved_sample_rate), 0) AS samples_per_second, "
        "COALESCE(SUM(rt.active_series), 0) AS observed_series, COALESCE(SUM(rt.sample_rate), 0) AS observed_samples_per_second, "
        "COALESCE(SUM(rt.queue_depth), 0) AS observed_queue_depth FROM telemetry_subscriptions s "
        "JOIN telemetry_device_configs c ON c.id = s.config_id AND c.tenant_id = s.tenant_id JOIN devices d ON d.id = c.device_id "
        "LEFT JOIN telemetry_subscription_runtime rt ON rt.subscription_id = s.id WHERE c.collector_id = ? AND s.deleted_at IS NULL AND s.desired_enabled = TRUE AND c.enabled = TRUE",
        (collector_id,),
    ).fetchone())
    return {
        "collector_id": collector_id, "measured_at": _now(),
        "limit": {
            "devices": int(collector.get("device_limit") or DEVICE_LIMIT), "series": int(collector.get("series_limit") or SERIES_LIMIT),
            "samples_per_second": float(collector.get("samples_per_second_limit") or SAMPLES_PER_SECOND_LIMIT),
            "message_bytes": int(collector.get("message_bytes_limit") or MESSAGE_BYTES_LIMIT), "queue_bytes": _queue_bytes_limit(),
        },
        "reserved": {"devices": int(data.get("devices") or 0), "series": int(data.get("series") or 0), "samples_per_second": float(data.get("samples_per_second") or 0), "message_bytes": 0, "queue_bytes": 0},
        "observed": {"devices": int(data.get("observed_devices") or 0), "series": int(data.get("observed_series") or 0), "samples_per_second": float(data.get("observed_samples_per_second") or 0), "message_bytes": None, "queue_bytes": None},
    }

def collector_capacity(collector_id: str, user: dict[str, Any]) -> dict[str, Any]:
    with _pg_conn() as conn:
        _require_telemetry_collector(conn, collector_id)
        return {**_capacity(conn, collector_id, user), **_collector_endpoint()}

def _load_subscription_for_write(conn, subscription_id: str, user: dict[str, Any], action: str, extra_cols: str) -> tuple[dict[str, Any], dict[str, Any]]:
    row = conn.execute(
        f"SELECT {_SUB_S_COLS}, {extra_cols} FROM telemetry_subscriptions s "
        "JOIN telemetry_device_configs c ON c.id = s.config_id AND c.tenant_id = s.tenant_id "
        "WHERE s.id = ? AND s.deleted_at IS NULL FOR UPDATE",
        (subscription_id,),
    ).fetchone()
    if not row:
        raise TelemetryServiceError("TELEMETRY_SUBSCRIPTION_NOT_FOUND", "Telemetry subscription not found", 404)
    item = _dict(row)
    device = _load_device(conn, item["device_id"], user, action)
    if device["tenant_id"] != str(item["tenant_id"]):
        raise TelemetryServiceError("TELEMETRY_SUBSCRIPTION_NOT_FOUND", "Telemetry subscription not found", 404)
    _require_telemetry_collector(conn, str(item["collector_id"]), lock=True)
    return item, device

def set_subscription_enabled(subscription_id: str, enabled: bool, user: dict[str, Any]) -> dict[str, Any]:
    with _pg_conn(transactional=True) as conn:
        row, device = _load_subscription_for_write(conn, subscription_id, user, "update", "c.collector_id, c.device_id, c.profile_id, c.tls_profile_id, c.allowed_sources, c.enabled AS config_enabled, c.tenant_id AS config_tenant")
        if enabled:
            _require_collector_endpoint()
            if not bool(row.get("config_enabled")):
                raise TelemetryServiceError("TELEMETRY_DEVICE_NOT_READY", "Save and enable the device Telemetry configuration first", 409)
            _validate_profile_device(_profile(conn, str(row["profile_id"])), device)
            tpl = _dict(conn.execute("SELECT metric_mappings, estimated_series, status FROM telemetry_subscription_templates WHERE id = ? AND tenant_id = ? AND version = ?", (row["template_id"], row["tenant_id"], row["template_version"])).fetchone())
            if not tpl or str(tpl.get("status") or "").upper() != "PUBLISHED":
                raise TelemetryServiceError("TELEMETRY_TEMPLATE_NOT_PUBLISHED", "Subscription template is not published", 409)
            if any(m.get("support_status") in {"UNKNOWN", "UNSUPPORTED"} for m in _validate_template_mappings(_json_value(tpl.get("metric_mappings"), []))):
                raise TelemetryServiceError("TELEMETRY_PATH_UNVERIFIED", "Template contains paths without supporting evidence")
            cap = _capacity(conn, str(row["collector_id"]), user)
            ex_on = bool(row.get("desired_enabled"))
            other_on = conn.execute("SELECT 1 FROM telemetry_subscriptions other JOIN telemetry_device_configs cfg ON cfg.id = other.config_id WHERE cfg.device_id = ? AND cfg.collector_id = ? AND other.deleted_at IS NULL AND other.desired_enabled = TRUE AND other.id <> ? LIMIT 1", (row["device_id"], row["collector_id"], subscription_id)).fetchone()
            res, lim = cap["reserved"], cap["limit"]
            if res["devices"] + (0 if ex_on or other_on else 1) > lim["devices"] or res["series"] + (0 if ex_on else int(row.get("reserved_series") or 0)) > lim["series"] or res["samples_per_second"] + (0 if ex_on else float(row.get("reserved_sample_rate") or 0)) > lim["samples_per_second"]:
                raise TelemetryServiceError("TELEMETRY_CAPACITY_EXCEEDED", "Telemetry collector capacity reservation would exceed the configured limit", 409)
        now, revision, action = _now(), int(row.get("revision") or 1) + 1, "ENABLE" if enabled else "DISABLE"
        conn.execute("UPDATE telemetry_subscriptions SET desired_enabled = ?, revision = ?, updated_at = ? WHERE id = ? AND tenant_id = ?", (bool(enabled), revision, now, subscription_id, row["tenant_id"]))
        job = _enqueue_publish_job(conn, row["tenant_id"], str(row["collector_id"]), action, f"subscription:{subscription_id}:{revision}:{action.lower()}", now, subscription_id=subscription_id)
        conn.execute(
            "INSERT INTO telemetry_subscription_runtime (subscription_id, tenant_id, connection_state, data_state, updated_at) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (subscription_id) DO UPDATE SET connection_state = EXCLUDED.connection_state, data_state = EXCLUDED.data_state, error_code = '', updated_at = EXCLUDED.updated_at",
            (subscription_id, row["tenant_id"], "AWAITING_DEVICE" if enabled else "DISABLED", "NO_DATA" if enabled else "STALE", now),
        )
        conn.commit()
        _audit_control_action(user, "TELEMETRY_SUBSCRIPTION_ENABLED" if enabled else "TELEMETRY_SUBSCRIPTION_DISABLED", "Telemetry subscription action queued", "telemetry_subscription", subscription_id, {"enabled": bool(enabled), "job_id": job["job_id"], "desired_version": job["desired_version"]})
        return job

def retry_subscription(subscription_id: str, user: dict[str, Any]) -> dict[str, Any]:
    return set_subscription_enabled(subscription_id, bool(_subscription_by_id(subscription_id, user).get("desired_enabled")), user)

def delete_subscription(subscription_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """Disable and soft-delete a subscription after queueing receiver publication."""
    with _pg_conn(transactional=True) as conn:
        item, _device = _load_subscription_for_write(conn, subscription_id, user, "delete", "c.collector_id, c.device_id")
        now, revision = _now(), int(item.get("revision") or 1) + 1
        conn.execute("UPDATE telemetry_subscriptions SET desired_enabled = FALSE, deleted_at = ?, revision = ?, updated_at = ? WHERE id = ? AND tenant_id = ?", (now, revision, now, subscription_id, item["tenant_id"]))
        job = _enqueue_publish_job(conn, item["tenant_id"], str(item["collector_id"]), "DELETE", f"subscription:{subscription_id}:{revision}:delete", now, subscription_id=subscription_id)
        conn.execute("UPDATE telemetry_subscription_runtime SET connection_state = 'DISABLED', data_state = 'STALE', updated_at = ? WHERE subscription_id = ?", (now, subscription_id))
        conn.commit()
        _audit_control_action(user, "TELEMETRY_SUBSCRIPTION_DELETED", "Telemetry subscription soft-deleted", "telemetry_subscription", subscription_id, {"job_id": job["job_id"], "desired_version": job["desired_version"]})
        return job

def record_receiver_status(collector_id: str, items: list[dict[str, Any]]) -> dict[str, Any]:
    """Batch-update PostgreSQL runtime rows from the authenticated receiver."""
    _require_postgres()
    if len(items) > 500:
        raise TelemetryServiceError("TELEMETRY_STATUS_BATCH_TOO_LARGE", "Status update contains too many subscriptions")
    with _pg_conn(transactional=True) as conn:
        _require_telemetry_collector(conn, collector_id)
        now, values = _now(), []
        for item in items:
            sub_id = str(item.get("subscription_id") or "").strip()
            if not sub_id:
                continue
            err_code = str(item.get("error_code") or "")[:120]
            last_recv, last_val, skew = item.get("last_received_at") or None, item.get("last_valid_at"), item.get("clock_skew_ms")
            if skew is not None:
                skew = max(-86_400_000, min(86_400_000, int(skew)))
            req_d, req_c = str(item.get("data_state") or "").upper(), str(item.get("connection_state") or "").upper()
            d_state = req_d if req_d in {"NO_DATA", "FRESH", "PARTIAL", "STALE", "INVALID"} else ("FRESH" if last_val and not err_code else "PARTIAL" if last_recv else "NO_DATA")
            c_state = req_c if req_c in {"DISABLED", "AWAITING_DEVICE", "CONNECTING", "CONNECTED", "ERROR"} else "CONNECTED"
            values.append((c_state, d_state, last_recv, last_val, max(0, min(int(item.get("active_series") or 0), SERIES_LIMIT)), max(0.0, min(float(item.get("sample_rate") or 0), SAMPLES_PER_SECOND_LIMIT)), max(0, int(item.get("dropped_samples") or 0)), skew, err_code, collector_id, now, sub_id, collector_id))
        updated = 0
        if values:
            cur = conn.execute_values_batch(
                "UPDATE telemetry_subscription_runtime AS r SET connection_state = v.c_state::text, data_state = v.d_state::text, "
                "last_received_at = COALESCE(v.l_recv::text, r.last_received_at), last_valid_at = v.l_val::text, active_series = v.a_series::bigint, "
                "sample_rate = v.s_rate::double precision, dropped_samples = v.dropped::bigint, clock_skew_ms = v.c_skew::bigint, "
                "error_code = v.e_code::text, owner_id = v.o_id::text, updated_at = v.u_at::text "
                "FROM (VALUES %s) AS v(c_state, d_state, l_recv, l_val, a_series, s_rate, dropped, c_skew, e_code, o_id, u_at, sub_id, col_id) "
                "JOIN telemetry_subscriptions s ON s.id::text = v.sub_id::text JOIN telemetry_device_configs c ON c.id = s.config_id AND c.tenant_id = s.tenant_id "
                "WHERE r.subscription_id = s.id AND s.deleted_at IS NULL AND c.collector_id::text = v.col_id::text AND s.desired_enabled = TRUE AND c.enabled = TRUE",
                values,
            )
            updated = max(0, int(getattr(cur, "rowcount", 0) or 0))
        conn.commit()
        return {"updated": updated, "received": len(items)}

def get_job(job_id: str, user: dict[str, Any]) -> dict[str, Any]:
    tenant = tenant_scope_for_user(user)
    with _pg_conn() as conn:
        row = conn.execute(f"SELECT {_JOB_COLS} FROM telemetry_config_jobs WHERE id = ?{' AND tenant_id = ?' if tenant else ''}", (job_id, tenant) if tenant else (job_id,)).fetchone()
        if not row:
            raise TelemetryServiceError("TELEMETRY_JOB_NOT_FOUND", "Telemetry job not found", 404)
        item = _dict(row)
        cfg_id = item.get("device_config_id")
        if not cfg_id and item.get("subscription_id"):
            sub = conn.execute("SELECT config_id FROM telemetry_subscriptions WHERE id = ? AND tenant_id = ?", (item["subscription_id"], item["tenant_id"])).fetchone()
            if not sub:
                raise TelemetryServiceError("TELEMETRY_JOB_NOT_FOUND", "Telemetry job not found", 404)
            cfg_id = _dict(sub)["config_id"]
        if cfg_id:
            cfg = conn.execute("SELECT device_id FROM telemetry_device_configs WHERE id = ? AND tenant_id = ?", (cfg_id, item["tenant_id"])).fetchone()
            if not cfg:
                raise TelemetryServiceError("TELEMETRY_JOB_NOT_FOUND", "Telemetry job not found", 404)
            _load_device(conn, str(_dict(cfg)["device_id"]), user, "view")
        return item

def _receiver_config(conn, collector_id: str) -> dict[str, Any]:
    from collectors.telemetry.normalizer import mapping_allowed_by_path_filters
    collector = _require_telemetry_collector(conn, collector_id)
    rows = conn.execute(
        "SELECT c.id AS config_id, c.tenant_id, c.asset_id, c.device_id, c.device_source_address, c.allowed_sources, c.tls_profile_id, "
        "d.hostname, d.vendor, d.platform, pa.asset_tag, pa.model, p.profile_key, p.adapter_key, tls.fingerprint, "
        "s.id AS subscription_id, s.name AS subscription_name, s.interval_seconds, s.path_filters, s.reserved_series, s.reserved_sample_rate, t.metric_mappings "
        "FROM telemetry_device_configs c JOIN devices d ON d.id = c.device_id AND d.asset_id = c.asset_id JOIN physical_assets pa ON pa.id = c.asset_id "
        "JOIN telemetry_protocol_profiles p ON p.id = c.profile_id LEFT JOIN telemetry_tls_profiles tls ON tls.id = c.tls_profile_id AND tls.tenant_id = c.tenant_id "
        "JOIN telemetry_subscriptions s ON s.config_id = c.id AND s.tenant_id = c.tenant_id JOIN telemetry_subscription_templates t ON t.id = s.template_id AND t.tenant_id = s.tenant_id AND t.version = s.template_version "
        "WHERE c.collector_id = ? AND c.enabled = TRUE AND s.deleted_at IS NULL AND s.desired_enabled = TRUE ORDER BY c.id, s.id",
        (collector_id,),
    ).fetchall()
    sources: dict[str, dict[str, Any]] = {}
    for raw in rows:
        row = _dict(raw)
        src = sources.setdefault(str(row["config_id"]), {
            "config_id": str(row["config_id"]), "tenant_id": str(row["tenant_id"]), "asset_id": str(row["asset_id"]),
            "device_id": str(row["device_id"]), "hostname": str(row.get("hostname") or ""), "asset_tag": str(row.get("asset_tag") or ""),
            "vendor": str(row.get("vendor") or ""), "platform": str(row.get("platform") or ""), "model": str(row.get("model") or ""),
            "protocol": str(row.get("adapter_key") or ""), "device_source_address": row.get("device_source_address"),
            "enabled": True, "certificate_ids": [], "allowed_source_ips": _json_value(row.get("allowed_sources"), []), "subscriptions": [],
        })
        if fp := str(row.get("fingerprint") or "").strip().lower().replace(":", ""):
            src["certificate_ids"].append("sha256:" + fp)
        pfilters = _json_value(row.get("path_filters"), [])
        src["subscriptions"].append({
            "id": str(row["subscription_id"]), "name": str(row["subscription_name"]), "enabled": True,
            "interval_seconds": int(row["interval_seconds"]), "reserved_sample_rate": float(row.get("reserved_sample_rate") or 0),
            "reserved_series": int(row.get("reserved_series") or 0), "path_filters": pfilters,
            "metric_mappings": [m for m in _json_value(row.get("metric_mappings"), []) if isinstance(m, dict) and mapping_allowed_by_path_filters(m, pfilters)],
        })
    ver = int(conn.execute("SELECT COALESCE(MAX(desired_version), 0) FROM telemetry_config_jobs WHERE collector_id = ?", (collector_id,)).fetchone()[0] or 0)
    has_no_tls = any(bool(s.get("allowed_source_ips")) and not s.get("certificate_ids") for s in sources.values())
    return {
        "collector_id": collector_id, "version": ver,
        "limits": {"series": int(collector.get("series_limit") or SERIES_LIMIT), "samples_per_second": float(collector.get("samples_per_second_limit") or SAMPLES_PER_SECOND_LIMIT)},
        "accept_insecure": has_no_tls or os.environ.get("TELEMETRY_ALLOW_INSECURE_IP_SOURCES", "0").strip().casefold() in {"1", "true", "yes", "on"},
        "sources": list(sources.values()),
    }

def _publish_receiver_config(collector_id: str) -> tuple[str, int, int]:
    lock_key = int.from_bytes(hashlib.sha256(f"telemetry-publish:{collector_id}".encode()).digest()[:8], "big", signed=True)
    locked = False
    with _pg_conn() as conn:
        try:
            conn.execute("SELECT pg_advisory_lock(?)", (lock_key,)).fetchone()
            locked = True
            cfg = _receiver_config(conn, collector_id)
            target = Path(os.environ.get("MONITORING_ARTIFACT_ROOT", "artifacts/monitoring")).resolve() / "runtime" / "telemetry" / "receiver.json"
            target.parent.mkdir(parents=True, exist_ok=True)
            body = json.dumps(cfg, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if len(body) > RECEIVER_CONFIG_BYTES_LIMIT:
                raise TelemetryServiceError("TELEMETRY_CONFIG_TOO_LARGE", "Receiver configuration exceeds the 8 MiB safety limit", 409)
            fd, tmp = tempfile.mkstemp(prefix=".receiver-", suffix=".tmp", dir=str(target.parent))
            try:
                with os.fdopen(fd, "wb") as out:
                    out.write(body)
                    out.flush()
                    os.fsync(out.fileno())
                os.chmod(tmp, 0o640)
                os.replace(tmp, target)
            finally:
                try:
                    if os.path.exists(tmp):
                        os.unlink(tmp)
                except OSError:
                    pass
            return hashlib.sha256(body).hexdigest(), len(cfg["sources"]), int(cfg["version"])
        finally:
            if locked:
                try:
                    conn.execute("SELECT pg_advisory_unlock(?)", (lock_key,)).fetchone()
                    conn.commit()
                except Exception:
                    conn.rollback()

def process_publish_job(job_id: str) -> None:
    """Publish a committed job into the local shared runtime volume."""
    with _pg_conn() as conn:
        try:
            job = conn.execute(f"SELECT {_JOB_COLS} FROM telemetry_config_jobs WHERE id = ? FOR UPDATE", (job_id,)).fetchone()
            if not job:
                return
            row = _dict(job)
            if str(row.get("state") or "").upper() not in {"QUEUED", "FAILED"}:
                return
            conn.execute("UPDATE telemetry_config_jobs SET state = 'RUNNING', attempt = attempt + 1, updated_at = ? WHERE id = ?", (_now(), job_id))
            conn.commit()
            _checksum, _src_cnt, pub_ver = _publish_receiver_config(str(row["collector_id"]))
            conn.execute("UPDATE telemetry_config_jobs SET state = 'SUCCEEDED', error_code = '', updated_at = ? WHERE id = ?", (_now(), job_id))
            if row.get("subscription_id"):
                cur = _dict(conn.execute("SELECT s.desired_enabled, c.enabled AS config_enabled FROM telemetry_subscriptions s JOIN telemetry_device_configs c ON c.id = s.config_id AND c.tenant_id = s.tenant_id WHERE s.id = ?", (row["subscription_id"],)).fetchone())
                on = bool(cur.get("desired_enabled")) and bool(cur.get("config_enabled"))
                conn.execute(
                    "UPDATE telemetry_subscription_runtime SET owner_id = ?, applied_version = ?, connection_state = CASE WHEN ? THEN 'AWAITING_DEVICE' ELSE 'DISABLED' END, data_state = CASE WHEN ? THEN 'NO_DATA' ELSE 'STALE' END, error_code = '', updated_at = ? WHERE subscription_id = ?",
                    (str(row["collector_id"]), pub_ver, on, on, _now(), row["subscription_id"]),
                )
            elif row.get("device_config_id"):
                conn.execute(
                    "UPDATE telemetry_subscription_runtime r SET owner_id = ?, applied_version = ?, connection_state = CASE WHEN s.desired_enabled AND c.enabled THEN 'AWAITING_DEVICE' ELSE 'DISABLED' END, data_state = CASE WHEN s.desired_enabled AND c.enabled THEN 'NO_DATA' ELSE 'STALE' END, error_code = '', updated_at = ? "
                    "FROM telemetry_subscriptions s JOIN telemetry_device_configs c ON c.id = s.config_id AND c.tenant_id = s.tenant_id WHERE r.subscription_id = s.id AND s.config_id = ? AND s.deleted_at IS NULL",
                    (str(row["collector_id"]), pub_ver, _now(), row["device_config_id"]),
                )
            conn.commit()
        except Exception:
            conn.rollback()
            try:
                conn.execute("UPDATE telemetry_config_jobs SET state = 'FAILED', error_code = 'PUBLISH_FAILED', updated_at = ? WHERE id = ?", (_now(), job_id))
                conn.commit()
            except Exception:
                conn.rollback()
            raise

def _parse_iso_utc(value: Any) -> datetime | None:
    text = str(value or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    return (dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt).astimezone(timezone.utc)

def _publish_retry_max_attempts() -> int:
    try:
        return max(1, int(os.environ.get("TELEMETRY_PUBLISH_RETRY_MAX_ATTEMPTS", "6")))
    except (TypeError, ValueError):
        return 6

def recover_pending_publish_jobs(*, stale_running_seconds: int = 120, limit: int = 50) -> dict[str, Any]:
    """Recover stuck QUEUED or stale RUNNING telemetry publish jobs after restarts."""
    if not _USE_PG:
        return {"checked": 0, "recovered": 0, "failed": 0, "job_ids": []}
    now_dt = datetime.now(timezone.utc)
    cutoff = now_dt - timedelta(seconds=max(1, int(stale_running_seconds)))
    candidates: list[str] = []
    with _pg_conn(transactional=True) as conn:
        now_iso, requeued = _now(), False
        for raw in conn.execute("SELECT id, state, updated_at FROM telemetry_config_jobs WHERE state IN ('QUEUED', 'RUNNING') ORDER BY created_at ASC LIMIT ?", (max(1, int(limit)),)).fetchall():
            item = _dict(raw)
            jid, st = str(item.get("id") or ""), str(item.get("state") or "").upper()
            if not jid:
                continue
            if st == "QUEUED":
                candidates.append(jid)
            elif st == "RUNNING" and ((upd := _parse_iso_utc(item.get("updated_at"))) is None or upd <= cutoff):
                conn.execute("UPDATE telemetry_config_jobs SET state = 'QUEUED', updated_at = ? WHERE id = ? AND state = 'RUNNING'", (now_iso, jid))
                requeued = True
                candidates.append(jid)
        for raw in conn.execute(
            "SELECT j.id, j.attempt, j.updated_at FROM telemetry_config_jobs j WHERE j.state = 'FAILED' AND COALESCE(j.attempt, 0) < ? "
            "AND NOT EXISTS (SELECT 1 FROM telemetry_config_jobs newer WHERE newer.collector_id = j.collector_id AND newer.state = 'SUCCEEDED' AND newer.created_at > j.created_at) "
            "ORDER BY j.created_at ASC LIMIT ?",
            (_publish_retry_max_attempts(), max(1, int(limit))),
        ).fetchall():
            item = _dict(raw)
            jid = str(item.get("id") or "")
            if not jid or jid in candidates:
                continue
            backoff = min(_PUBLISH_RETRY_MAX_BACKOFF_SECONDS, _PUBLISH_RETRY_BASE_SECONDS * (2 ** (max(1, int(item.get("attempt") or 1)) - 1)))
            if (upd := _parse_iso_utc(item.get("updated_at"))) is None or (now_dt - upd).total_seconds() >= backoff:
                candidates.append(jid)
        if requeued:
            conn.commit()
    recovered, failed, recovered_ids = 0, 0, []
    for jid in candidates:
        try:
            process_publish_job(jid)
            recovered += 1
            recovered_ids.append(jid)
        except Exception:
            failed += 1
            logger.warning("Telemetry publish job recovery failed job_id=%s", jid, exc_info=True)
    return {"checked": len(candidates), "recovered": recovered, "failed": failed, "job_ids": recovered_ids}

def _pb_varint(value: int) -> bytes:
    v, out = max(0, int(value)), bytearray()
    while v > 0x7F:
        out.append((v & 0x7F) | 0x80)
        v >>= 7
    out.append(v)
    return bytes(out)

def _pb_field_varint(field_number: int, value: int) -> bytes:
    return _pb_varint((field_number << 3) | 0) + _pb_varint(value)

def _pb_field_bytes(field_number: int, payload: bytes) -> bytes:
    return _pb_varint((field_number << 3) | 2) + _pb_varint(len(payload)) + payload

def _pb_cisco_kv_field(name: str, value: Any, *, timestamp: int | None = None) -> bytes:
    """Encode one Cisco ``telemetry.TelemetryField`` recursively for simulation/tests."""
    buf = bytearray()
    if timestamp is not None:
        buf.extend(_pb_field_varint(1, int(timestamp)))
    if name:
        buf.extend(_pb_field_bytes(2, name.encode("utf-8")))
    if isinstance(value, dict):
        for k, v in value.items():
            buf.extend(_pb_field_bytes(15, _pb_cisco_kv_field(str(k), v)))
    elif isinstance(value, list):
        for item in value:
            buf.extend(_pb_field_bytes(15, _pb_cisco_kv_field("", item)))
    elif isinstance(value, bool):
        buf.extend(_pb_field_varint(6, 1 if value else 0))
    elif isinstance(value, int):
        buf.extend(_pb_field_varint(8, value) if value >= 0 else _pb_field_varint(10, ((value << 1) ^ (value >> 63)) & ((1 << 64) - 1)))
    elif isinstance(value, float):
        buf.extend(_pb_varint((11 << 3) | 1) + struct.pack("<d", value))
    elif value is not None:
        buf.extend(_pb_field_bytes(5, str(value).encode("utf-8")))
    return bytes(buf)

def _pb_cisco_telemetry_gpbkv(encoding_path: str, hostname: str, now_ms: int, rows: list[dict[str, Any]]) -> bytes:
    buf = bytearray(_pb_field_bytes(1, hostname.encode("utf-8")) + _pb_field_bytes(3, b"nexora-sim") + _pb_field_bytes(6, encoding_path.encode("utf-8")) + _pb_field_varint(8, 1) + _pb_field_varint(9, now_ms) + _pb_field_varint(10, now_ms))
    for row in rows:
        ef = bytearray(_pb_field_varint(1, int(row.get("timestamp") or now_ms)))
        for k in ("keys", "content"):
            if isinstance(row.get(k), dict):
                ef.extend(_pb_field_bytes(15, _pb_cisco_kv_field(k, row[k])))
        buf.extend(_pb_field_bytes(11, bytes(ef)))
    buf.extend(_pb_field_varint(13, now_ms))
    return bytes(buf)

def _build_official_sample_document(source_path: str, hostname: str, now_ms: int) -> dict[str, Any]:
    pl = source_path.strip().casefold()
    def _cisco(keys: dict[str, Any], content: dict[str, Any]) -> dict[str, Any]:
        return {"encoding_path": source_path, "rows": [{"timestamp": now_ms, "keys": keys, "content": content}]}
    def _h3c(notif: dict[str, Any]) -> dict[str, Any]:
        return {"Timestamp": now_ms, "notification": notif}
    rules: list[tuple[str, dict[str, Any]]] = [
        ("board-cpu-info", {"sensor_path": source_path, "board-cpu-infos": {"board-cpu-info": [{"position": "0", "slot-id": "0", "system-cpu-usage": 23}]}}),
        ("board-memory-info", {"sensor_path": source_path, "board-memory-infos": {"board-memory-info": [{"position": "0", "slot-id": "0", "os-memory-usage": 46}]}}),
        ("common-statistics", {"sensor_path": source_path, "interfaces": {"interface": [{"name": "10GE1/0/1", "common-statistics": {"receive-byte": "984521000", "send-byte": "541209000"}}, {"name": "10GE1/0/2", "common-statistics": {"receive-byte": "312490000", "send-byte": "209884000"}}]}}),
        ("mib-statistics", {"sensor_path": source_path, "interfaces": {"interface": [{"name": "10GE1/0/1", "mib-statistics": {"receive-error-packet": "0", "send-drop-packet": "2"}}]}}),
        ("optical-info", {"sensor_path": source_path, "ports": {"port": [{"position": "10GE1/0/1", "optical-info": {"rx-power": "-2.4", "tx-power": "-1.8"}}]}}),
        ("temperature-info", {"sensor_path": source_path, "temperature-infos": {"temperature-info": [{"position": "Slot1", "current-temperature": 40}]}}),
        ("cpuinfo", {"sensor_path": source_path, "cpuInfos": {"cpuInfo": [{"position": "0", "systemCpuUsage": 21}, {"position": "1", "systemCpuUsage": 17}]}}),
        ("memoryinfo", {"sensor_path": source_path, "memoryInfos": {"memoryInfo": [{"position": "0", "osMemoryUsage": 44}]}}),
        ("ifstatistics", {"sensor_path": source_path, "interfaces": {"interface": [{"ifName": "10GE1/0/1", "ifStatistics": {"receiveByte": 984521000, "sendByte": 541209000, "receiveErrorPacket": 0, "sendDropPacket": 2}}, {"ifName": "10GE1/0/2", "ifStatistics": {"receiveByte": 312490000, "sendByte": 209884000, "receiveErrorPacket": 0, "sendDropPacket": 0}}]}}),
        ("huawei-ifm:ifm/interfaces/interface", {"sensor_path": source_path, "interfaces": {"interface": [{"ifName": "10GE1/0/1", "name": "10GE1/0/1", "ifSpeed": 10000000000, "bandwidth": 10000000000}, {"ifName": "10GE1/0/2", "name": "10GE1/0/2", "ifSpeed": 10000000000, "bandwidth": 10000000000}]}}),
        ("opticalinfo", {"sensor_path": source_path, "ports": {"port": [{"position": "10GE1/0/1", "opticalInfo": {"rxPower": -2.4, "txPower": -1.8, "temperature": 36}}, {"position": "10GE1/0/2", "opticalInfo": {"rxPower": -3.1, "txPower": -2.0, "temperature": 37}}]}}),
        ("temperatureinfo", {"sensor_path": source_path, "temperatureInfos": {"temperatureInfo": [{"position": "Slot1", "currentTemperature": 41}]}}),
        ("fans/fan", {"sensor_path": source_path, "fans": {"fan": [{"position": "FAN1", "speed": 6400}]}}),
        ("qosportqueuestatinfo", {"sensor_path": source_path, "qosPortQueueStatInfos": {"qosPortQueueStatInfo": [{"ifName": "10GE1/0/1", "discardedPackets": 3}]}}),
        ("pfcportstatistic", {"sensor_path": source_path, "pfcPortStatistics": {"pfcPortStatistic": [{"ifName": "10GE1/0/1", "rxPauseFrames": 12}]}}),
        ("cisco-ios-xe-process-cpu-oper", _cisco({"cpu": "system"}, {"five-seconds": 19, "one-minute": 18})),
        ("cisco-ios-xe-memory-oper", _cisco({"name": "Processor"}, {"used-percent": 43.5})),
        ("cisco-ios-xe-interfaces-oper", _cisco({"name": "GigabitEthernet1/0/1"}, {"in-octets": 1842910400, "out-octets": 912341200, "in-errors": 0, "out-discards": 1})),
        ("cisco-ios-xe-environment-oper", _cisco({"name": "Temp: Inlet"}, {"current-reading": 36})),
        ("sys/procsys", _cisco({"dn": "sys/procsys"}, {"cpuPct": 16, "memUsedPct": 39})),
        ("sys/intf", _cisco({"id": "eth1/1"}, {"in-octets": 2481024000, "out-octets": 1124809100, "in-errors": 0, "out-discards": 2})),
        ("sys/ch", _cisco({"id": "Module-1"}, {"currTemp": 38})),
        ("cisco-ios-xr-wdsysmon-fd-oper", _cisco({"node-name": "0/RP0/CPU0"}, {"total-cpu-one-minute": 14})),
        ("cisco-ios-xr-nto-misc-oper", _cisco({"node-name": "0/RP0/CPU0"}, {"used-percent": 41.2})),
        ("cisco-ios-xr-infra-statsd-oper", _cisco({"interface-name": "HundredGigE0/0/0/0"}, {"bytes-received": 4912004100, "bytes-sent": 3218901200, "input-errors": 0, "output-drops": 1})),
        ("cisco-ios-xr-envmon-oper", _cisco({"name": "RP0 Inlet"}, {"value-brief": 37})),
        ("device/cpus", _h3c({"Device": {"CPUs": [{"Slot": "1", "CPUUsage": 18}]}})),
        ("diagnostic/memories", _h3c({"Diagnostic": {"Memories": [{"Slot": "1", "UsedRatio": 42}]}})),
        ("ifmgr/interfaces", _h3c({"Ifmgr": {"Interfaces": [{"Name": "FortyGigE1/0/53", "OperStatus": 1}, {"Name": "GigabitEthernet1/0/2", "OperStatus": 1}]}})),
        ("ifmgr/statistics", _h3c({"Ifmgr": {"Statistics": [{"Name": "FortyGigE1/0/53", "InOctets": 1482910400, "OutOctets": 892341200, "InErrors": 0, "OutDiscards": 1}, {"Name": "GigabitEthernet1/0/2", "InOctets": 249102400, "OutOctets": 124809100, "InErrors": 0, "OutDiscards": 0}]}})),
        ("device/transceivers", _h3c({"Device": {"Transceivers": [{"Name": "FortyGigE1/0/53", "RxPower": -2.1, "TxPower": -1.6}, {"Name": "Ten-GigabitEthernet1/0/1", "RxPower": -3.4, "TxPower": -2.2}]}})),
        ("device/physicalentities", _h3c({"Device": {"PhysicalEntities": [{"Name": "Slot 1 Switchboard", "Temperature": 39}]}})),
        ("buffermonitor/bufferusages", _h3c({"BufferMonitor": {"BufferUsages": [{"InterfaceName": "FortyGigE1/0/53", "UsedBytes": 65536}]}})),
        ("buffermonitor/headroomusages", _h3c({"BufferMonitor": {"HeadroomUsages": [{"InterfaceName": "FortyGigE1/0/53", "UsedBytes": 4096}]}})),
        ("buffermonitor/egressdrops", _h3c({"BufferMonitor": {"EgressDrops": [{"InterfaceName": "FortyGigE1/0/53", "DropPackets": 0}]}})),
        ("session/statistics", _h3c({"Session": {"Statistics": {"CurrentSessions": 18420}}})),
        ("wlan/apstatistics", _h3c({"WLAN": {"APStatistics": {"OnlineAPCount": 64}}})),
        ("ifmgr/devicecapabilities", _h3c({"Ifmgr": {"DeviceCapabilities": {"MinMTU": 46, "MaxMTU": 9216}}})),
        ("syslog/logbuffer", _h3c({"Syslog": {"LogBuffer": {"BufferSize": 512, "LogCount": 24}}})),
    ]
    for k, v in rules:
        if k in pl:
            v["msg_timestamp"] = now_ms
            return v
    return {"sensor_path": source_path, "Timestamp": now_ms, "msg_timestamp": now_ms, "hostname": hostname, "value": 1}

def _tag_simulated_sample(sample_line: str) -> str:
    """Ensure simulated Prometheus samples carry simulated="true" without corrupting syntax."""
    try:
        identity, val_str, ts_str = sample_line.rsplit(" ", 2)
    except ValueError:
        return sample_line
    if 'simulated="true"' in identity:
        return sample_line
    if "{" in identity and identity.endswith("}"):
        prefix, body = identity[:-1].split("{", 1)
        tagged = f'{prefix}{{{body},simulated="true"}}' if body.strip() else f'{prefix}{{simulated="true"}}'
    else:
        tagged = f'{identity}{{simulated="true"}}'
    return f"{tagged} {val_str} {ts_str}"

def simulate_subscription_push(subscription_id: str, user: dict[str, Any]) -> dict[str, Any]:
    """Simulate an official Huawei, H3C, or Cisco gRPC Dial-out wire frame push without mutating production runtime."""
    from collectors.telemetry.normalizer import mapping_allowed_by_path_filters, normalize_message
    from collectors.telemetry.wire import decode_cisco_mdt_dialout_args, decode_cisco_telemetry_gpbkv, decode_h3c_v2_dialout, decode_h3c_v3_json, decode_huawei_service_args
    with _pg_conn() as conn:
        sub_row = conn.execute(
            f"SELECT {_SUB_S_COLS}, c.collector_id, c.device_id, c.asset_id, c.profile_id, c.enabled AS config_enabled, "
            "d.hostname, d.vendor, d.platform, p.profile_key, p.adapter_key, t.metric_mappings "
            "FROM telemetry_subscriptions s JOIN telemetry_device_configs c ON c.id = s.config_id AND c.tenant_id = s.tenant_id "
            "JOIN devices d ON d.id = c.device_id JOIN telemetry_protocol_profiles p ON p.id = c.profile_id "
            "JOIN telemetry_subscription_templates t ON t.id = s.template_id AND t.tenant_id = s.tenant_id AND t.version = s.template_version "
            "WHERE s.id = ? AND s.deleted_at IS NULL",
            (subscription_id,),
        ).fetchone()
        if not sub_row:
            raise TelemetryServiceError("TELEMETRY_SUBSCRIPTION_NOT_FOUND", "Telemetry subscription not found", 404)
        row = _dict(sub_row)
        device = _load_device(conn, str(row["device_id"]), user, "update")
    current_runtime = dict(_subscription_by_id(subscription_id, user).get("runtime") or {})
    adapter_key = str(row.get("adapter_key") or row.get("profile_key") or "").casefold()
    pfilters = _json_value(row.get("path_filters"), [])
    allowed_mappings = [m for m in _json_value(row.get("metric_mappings"), []) if isinstance(m, dict) and mapping_allowed_by_path_filters(m, pfilters)]
    paths = list(dict.fromkeys(str(m.get("source_path") or "").strip() for m in allowed_mappings if m.get("source_path")))
    now_ms, hostname = int(datetime.now(timezone.utc).timestamp() * 1000), str(device.get("hostname") or "switch-sim")
    device_ctx = {k: device.get(k) for k in ("tenant_id", "asset_id", "device_id", "vendor", "platform")} | {"hostname": hostname}
    sub_ctx = {"id": subscription_id, "metric_mappings": allowed_mappings}
    samples_all: list[str] = []
    decoded_frames: list[dict[str, Any]] = []
    def _norm(payload: bytes, spath: str, ts: Any, frame_meta: dict[str, Any]) -> None:
        s = normalize_message(payload=payload, source_path=spath, source_timestamp=ts, device=device_ctx, subscription=sub_ctx)
        samples_all.extend(s)
        decoded_frames.append({**frame_meta, "sample_count": len(s)})
    if "cisco" in adapter_key:
        wire_format = "mdt_grpc_dialout.gRPCMdtDialout / MdtDialoutArgs(encode-kvgpb)"
        for spath in paths:
            doc = _build_official_sample_document(spath, hostname, now_ms)
            inner = _pb_cisco_telemetry_gpbkv(spath, hostname, now_ms, doc["rows"] if isinstance(doc.get("rows"), list) else [])
            raw_pb = _pb_field_varint(1, 4001) + _pb_field_bytes(2, inner)
            req_id, payload_bytes, _ = decode_cisco_mdt_dialout_args(raw_pb)
            decoded = decode_cisco_telemetry_gpbkv(payload_bytes)
            _norm(json.dumps(decoded, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), str(decoded.get("encoding_path") or spath), decoded.get("msg_timestamp") or now_ms, {"request_id": req_id, "encoding": "kvgpb", "sensor_path": spath, "wire_bytes": len(raw_pb)})
    elif "huawei" in adapter_key:
        wire_format = "huawei_dialout.gRPCDataservice / serviceArgs(packed_data_json)"
        packed = json.dumps({"telemetry": [_build_official_sample_document(p, hostname, now_ms) for p in paths]}, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        raw_pb = _pb_field_varint(1, 1001) + _pb_field_bytes(6, packed)
        encoding, dec_payload = decode_huawei_service_args(raw_pb)
        for rec in json.loads(dec_payload.decode("utf-8")).get("telemetry", []):
            spath = str(rec.get("sensor_path") or "")
            _norm(json.dumps(rec, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), spath, rec.get("msg_timestamp"), {"encoding": encoding, "sensor_path": spath, "wire_bytes": len(raw_pb)})
    elif "v3" in adapter_key:
        wire_format = "grpc_dialout_v3.gRPCDialoutV3 / TelemetryPacked(3-layer JSON)"
        packed_recs = bytearray()
        for spath in paths:
            doc_bytes = json.dumps(_build_official_sample_document(spath, hostname, now_ms), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            packed_recs.extend(_pb_field_bytes(1, _pb_field_bytes(16, spath.encode("utf-8")) + _pb_field_varint(19, now_ms) + _pb_field_bytes(24, doc_bytes)))
        raw_pb = _pb_field_varint(1, 2001) + _pb_field_bytes(2, bytes(packed_recs))
        req_id, _total, dec_recs = decode_h3c_v3_json(raw_pb)
        for spath, ts, rec_bytes in dec_recs:
            _norm(rec_bytes, spath, ts, {"request_id": req_id, "sensor_path": spath, "wire_bytes": len(raw_pb)})
    else:
        wire_format = "grpc_dialout.GRPCDialout / DialoutMsg(2-layer JSON)"
        dev_msg = _pb_field_bytes(1, b"H3C") + _pb_field_bytes(2, hostname.encode("utf-8"))
        for spath in paths:
            doc_bytes = json.dumps(_build_official_sample_document(spath, hostname, now_ms), ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            raw_pb = _pb_field_bytes(1, dev_msg) + _pb_field_bytes(2, spath.encode("utf-8")) + _pb_field_bytes(3, doc_bytes)
            producer, dev_name, dpath, dbody = decode_h3c_v2_dialout(raw_pb)
            _norm(dbody, dpath, json.loads(dbody.decode("utf-8")).get("Timestamp"), {"producer": producer, "device": dev_name, "sensor_path": dpath, "wire_bytes": len(raw_pb)})
    samples_all = [_tag_simulated_sample(line) for line in samples_all]
    now_iso, sample_rate = _now(), round(len(samples_all) / float(max(1, int(row.get("interval_seconds") or 10))), 2)
    written_vm, vm_url = False, ""
    if samples_all:
        try:
            vm_url = os.environ.get("TELEMETRY_REMOTE_WRITE_URL", "").strip() or f"{os.environ.get('VICTORIAMETRICS_URL', 'http://127.0.0.1:8428').strip().rstrip('/')}/api/v1/import/prometheus"
            vm_lines, host_seed, offsets = [], sum(ord(ch) for ch in hostname) % 11, (-300_000, -240_000, -180_000, -120_000, -60_000, 0)
            for line in samples_all:
                try:
                    ident, val_s, ts_s = line.rsplit(" ", 2)
                    bval, bts, mname = float(val_s), int(ts_s), ident.split("{", 1)[0].lower()
                    is_ctr = any(t in mname for t in ("octets", "bytes", "packets", "errors", "discards", "drop", "pause"))
                    for idx, delta in enumerate(offsets):
                        if is_ctr:
                            inc = max(125_000.0, abs(bval) * 0.002) if ("octets" in mname or "bytes" in mname) else max(1.0, abs(bval) * 0.05)
                            vi = max(0.0, bval - (len(offsets) - 1 - idx) * inc)
                        else:
                            vi = round(bval * (1.0 + ((idx + host_seed) % 5 - 2) * 0.02), 3)
                        vm_lines.append(f"{ident} {vi:.15g} {bts + delta}")
                except Exception:
                    vm_lines.append(line)
            req = urllib.request.Request(vm_url, data=("\n".join(vm_lines) + "\n").encode("utf-8"), headers={"Content-Type": "text/plain; version=0.0.4"}, method="POST")
            with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(req, timeout=2.0) as resp:
                written_vm = 200 <= int(getattr(resp, "status", 200)) < 300
        except Exception:
            logger.debug("Simulated telemetry samples were not written to VictoriaMetrics (offline or unreachable)", exc_info=True)
    return {
        "subscription_id": subscription_id, "device_id": str(row["device_id"]), "hostname": hostname,
        "vendor": str(device.get("vendor") or ""), "protocol_profile": str(row.get("profile_key") or ""),
        "wire_format": wire_format, "simulated_only": True, "simulated_paths": paths, "decoded_frames": decoded_frames,
        "active_series": len(samples_all), "sample_rate": sample_rate, "metrics_written_to_vm": written_vm,
        "vm_import_url": vm_url, "normalized_samples": samples_all,
        "runtime": {**current_runtime, "connection_state": "CONNECTED", "data_state": "FRESH", "last_received_at": now_iso, "last_valid_at": now_iso, "active_series": len(samples_all), "samples_per_second": sample_rate, "clock_skew_ms": 0, "error": None, "updated_at": now_iso, "simulated": True},
    }
