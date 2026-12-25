"""V1 knowledge-source service backed only by the V1 document projection."""
from __future__ import annotations
from contextlib import contextmanager
import copy, hashlib, json, re, time, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import SplitResult, urlsplit, urlunsplit
import yaml
import database as _database
from core.rbac import authorize_resource
from core.tenant_policy import tenant_id_for_write, tenant_scope_for_user, tenant_scope_is_enabled
from database import get_db_connection
from services.audit_service import log_audit_event
from services.source_version_manifest_service import SourceVersionManifestError, build_source_version_manifest

REGISTRY_STATUSES = {"draft", "active", "disabled", "archived", "deleted", "quarantined", "purged"}
VERSION_STATUSES = REGISTRY_STATUSES | {"fetched", "verified", "failed", "observed"}
SOURCE_TYPES = {"official_vendor", "official_product", "enterprise", "internal", "user_upload", "api"}
_OFFICIAL_KINDS = {"official_url", "product_page", "configuration_guide", "command_reference", "release_note", "troubleshooting_guide", "product_support"}
SOURCE_KINDS = _OFFICIAL_KINDS | {"enterprise", "internal", "user_upload", "api"}
TRUST_LEVELS = {"official", "reviewed", "internal", "untrusted"}
_CAT_SOURCE_KIND_TO_TYPE = {k: ("official_vendor" if k == "official_url" else "official_product") for k in _OFFICIAL_KINDS}
_TYPE_DEFAULT_KIND = {"official_vendor": "official_url", "official_product": "product_page", "enterprise": "enterprise", "internal": "internal", "user_upload": "user_upload", "api": "api"}
_SENSITIVE_KEY_PARTS = {"password", "passwd", "token", "secret", "private_key", "authorization", "cookie", "api_key", "apikey", "credential"}
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f]")
_MAX_METADATA_BYTES = 256 * 1024
_DEFAULT_COLLECTION_POLICY: dict[str, Any] = {
    "http_methods": ["GET", "HEAD"], "user_agent": "NexoraKnowledgeEngine/1.0", "timeout_seconds": 15,
    "max_bytes": 20_000_000, "redirect_limit": 3, "rate_limit_per_minute": 30, "robots_policy": "respect",
    "parser_name": "html", "parser_version": "1.0.0",
    "content_types": ["text/html", "text/plain", "application/pdf", "application/json", "application/xml"],
    "headers_allowlist": [], "retry_policy": {"max_attempts": 2, "retry_4xx": False, "retry_5xx": True},
}

class SourceRegistryError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400, details: Any = None):
        super().__init__(message)
        self.code, self.message, self.status_code, self.details = code, message, status_code, details

@contextmanager
def _db():
    conn = get_db_connection()
    try:
        yield conn
    finally:
        conn.close()

def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _actor(user: dict[str, Any]) -> str:
    return str(user.get("id") or user.get("user_id") or user.get("username") or "system")

def _text(value: Any) -> str:
    return str(value or "").strip()

def _pg_bool(val: bool) -> Any:
    return bool(val) if _database._USE_PG else (1 if val else 0)

def _row_dict(row: Any) -> dict[str, Any] | None:
    if not row:
        return None
    return {str(k): row[k] for k in row.keys()} if hasattr(row, "keys") else dict(row)

def _json_load(value: Any, default: Any = None) -> Any:
    if isinstance(value, (dict, list)):
        return value
    adapted = getattr(value, "adapted", None)
    if adapted is not None and adapted is not value:
        return _json_load(adapted, default)
    if value is None or value == "":
        return copy.deepcopy(default if default is not None else {})
    try:
        return json.loads(str(value))
    except (TypeError, ValueError, json.JSONDecodeError):
        return copy.deepcopy(default if default is not None else {})

def _json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)

def _db_json(value: Any) -> Any:
    value = value if isinstance(value, (dict, list)) else {}
    if _database._USE_PG:
        try:
            from psycopg2.extras import Json
            return Json(value, dumps=_json_dumps)
        except ImportError:
            pass
    return _json_dumps(value)

def _assert_no_secrets(value: Any, path: str = "") -> None:
    if isinstance(value, dict):
        for k, item in value.items():
            sub = f"{path}.{k}" if path else str(k)
            if any(part in str(k).lower() for part in _SENSITIVE_KEY_PARTS):
                raise SourceRegistryError("SECRET_FIELD_FORBIDDEN", f"Secret-bearing field is not allowed in {path or 'source metadata'}", details={"field": sub})
            _assert_no_secrets(item, sub)
    elif isinstance(value, (list, tuple)):
        for i, item in enumerate(value):
            _assert_no_secrets(item, f"{path}[{i}]")
    elif isinstance(value, str) and ("bearer " in value.lower() or "basic " in value.lower()):
        raise SourceRegistryError("SECRET_VALUE_FORBIDDEN", "Authorization material is not allowed in source metadata")

def _canonicalize_url(value: Any) -> tuple[str, str, int, str]:
    raw = _text(value)
    if not raw or len(raw) > 4096 or _CONTROL_RE.search(raw):
        raise SourceRegistryError("INVALID_URL", "canonical_url must be a bounded absolute URL")
    try:
        parsed: SplitResult = urlsplit(raw)
        host, port = parsed.hostname or "", parsed.port
    except ValueError as exc:
        raise SourceRegistryError("INVALID_URL", "canonical_url has an invalid host or port") from exc
    if parsed.scheme.lower() != "https":
        raise SourceRegistryError("URL_SCHEME_FORBIDDEN", "Only HTTPS source URLs are accepted")
    if parsed.username is not None or parsed.password is not None:
        raise SourceRegistryError("URL_USERINFO_FORBIDDEN", "URL userinfo is not allowed")
    if parsed.fragment:
        raise SourceRegistryError("URL_FRAGMENT_FORBIDDEN", "URL fragments are not part of source identity")
    if parsed.query:
        raise SourceRegistryError("URL_QUERY_FORBIDDEN", "Query parameters are not allowed in source identity")
    if not host:
        raise SourceRegistryError("INVALID_URL", "canonical_url must include a hostname")
    try:
        host = host.rstrip(".").encode("idna").decode("ascii").lower()
    except UnicodeError as exc:
        raise SourceRegistryError("INVALID_URL", "Hostname is not valid IDNA") from exc
    if "*" in host or host.startswith("."):
        raise SourceRegistryError("WILDCARD_HOST_FORBIDDEN", "Wildcard hosts are not allowed")
    if port not in (None, 443):
        raise SourceRegistryError("URL_PORT_FORBIDDEN", "Only HTTPS port 443 is accepted")
    path = parsed.path or "/"
    if "\\" in path or re.search(r"(?i)%2e|%2f|%5c", path):
        raise SourceRegistryError("URL_PATH_ENCODING_FORBIDDEN", "Encoded path traversal or separators are not allowed")
    segments: list[str] = []
    for seg in path.split("/"):
        if seg in ("", "."):
            continue
        if seg == "..":
            if segments:
                segments.pop()
            continue
        segments.append(seg)
    norm_path = "/" + "/".join(segments)
    if path.endswith("/") and not norm_path.endswith("/"):
        norm_path += "/"
    return urlunsplit(("https", host, norm_path or "/", "", "")), host, 443, norm_path or "/"

def _load_official_allowlist() -> dict[str, list[dict[str, Any]]]:
    arch = Path(__file__).resolve().parents[2] / "docs" / "knowledge-engine" / "architecture"
    entries: dict[str, list[dict[str, Any]]] = {}
    for idx, p in enumerate((arch / "CAT-001-OFFICIAL-SOURCE-ALLOWLIST.yaml", arch / "CAT-001-OFFICIAL-SOURCE-ALLOWLIST-EXTENSIONS.yaml")):
        if idx == 1 and not p.exists():
            continue
        try:
            doc = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
        except (OSError, yaml.YAMLError) as exc:
            raise SourceRegistryError("ALLOWLIST_UNAVAILABLE", "Official source allowlist is unavailable", status_code=503) from exc
        for v in doc.get("vendor_entries") or []:
            v_info = {k: _text(v.get(k)) for k in ("vendor", "vendor_key", "product_family", "platform_code", "os_family")}
            kinds = {_text(i) for i in v.get("allowed_source_kinds") or []}
            for he in v.get("official_hosts") or []:
                h = _text(he.get("host")).lower()
                if h and "*" not in h:
                    entries.setdefault(h, []).append({**v_info, "path_prefixes": [_text(i) for i in he.get("path_prefixes") or []], "allowed_source_kinds": kinds})
    return entries

def _normalize_type(source_type: Any, source_kind: Any = None) -> tuple[str, str]:
    rt, rk = _text(source_type).lower(), _text(source_kind).lower()
    if rt in _CAT_SOURCE_KIND_TO_TYPE:
        if rk and rk != rt:
            raise SourceRegistryError("SOURCE_TYPE_KIND_MISMATCH", "source_type and source_kind describe different source classes")
        return _CAT_SOURCE_KIND_TO_TYPE[rt], rt
    if rt not in SOURCE_TYPES:
        raise SourceRegistryError("UNKNOWN_SOURCE_TYPE", "source_type is not in the source allowlist")
    rk = rk or _TYPE_DEFAULT_KIND[rt]
    if rk not in SOURCE_KINDS:
        raise SourceRegistryError("UNKNOWN_SOURCE_KIND", "source_kind is not in the source taxonomy")
    if rk in _CAT_SOURCE_KIND_TO_TYPE and _CAT_SOURCE_KIND_TO_TYPE[rk] != rt:
        raise SourceRegistryError("SOURCE_TYPE_KIND_MISMATCH", "source_kind is incompatible with source_type")
    return rt, rk

def _normalize_metadata(value: Any, *, user: dict[str, Any], source_type: str, now: str) -> dict[str, Any]:
    if value is not None and not isinstance(value, dict):
        raise SourceRegistryError("INVALID_METADATA", "metadata must be an object")
    md = copy.deepcopy(value) if isinstance(value, dict) else {}
    _assert_no_secrets(md)
    if source_type in {"official_vendor", "official_product"}:
        md.setdefault("reviewer", _text(user.get("username") or _actor(user)))
        md.setdefault("reviewed_at", now)
        md.setdefault("terms_review_status", "pending")
    if len(_json_dumps(md).encode("utf-8")) > _MAX_METADATA_BYTES:
        raise SourceRegistryError("METADATA_TOO_LARGE", "metadata exceeds the 256 KiB limit")
    return md

def _normalize_policy(value: Any) -> dict[str, Any]:
    if value is not None and not isinstance(value, dict):
        raise SourceRegistryError("INVALID_COLLECTION_POLICY", "collection_policy must be an object")
    policy = copy.deepcopy(_DEFAULT_COLLECTION_POLICY)
    if isinstance(value, dict):
        policy.update(copy.deepcopy(value))
    _assert_no_secrets(policy)
    methods = [_text(i).upper() for i in policy.get("http_methods") or []]
    if not methods or any(i not in {"GET", "HEAD"} for i in methods):
        raise SourceRegistryError("HTTP_METHOD_FORBIDDEN", "collection_policy.http_methods may contain only GET and HEAD")
    if len(set(methods)) != len(methods):
        raise SourceRegistryError("HTTP_METHOD_DUPLICATE", "collection_policy.http_methods must not contain duplicates")
    policy["http_methods"] = methods
    ua = _text(policy.get("user_agent"))
    if not ua or len(ua) > 256 or _CONTROL_RE.search(ua):
        raise SourceRegistryError("INVALID_USER_AGENT", "collection_policy.user_agent is required and bounded")
    try:
        nums = {k: int(policy.get(k)) for k in ("timeout_seconds", "max_bytes", "redirect_limit", "rate_limit_per_minute")}
    except (TypeError, ValueError) as exc:
        raise SourceRegistryError("INVALID_COLLECTION_POLICY", "collection policy numeric limits must be integers") from exc
    for k, lo, hi, code, msg in (
        ("timeout_seconds", 1, 120, "INVALID_TIMEOUT", "timeout_seconds must be between 1 and 120"),
        ("max_bytes", 1_024, 100_000_000, "INVALID_MAX_BYTES", "max_bytes must be between 1 KiB and 100 MB"),
        ("redirect_limit", 0, 10, "INVALID_REDIRECT_LIMIT", "redirect_limit must be between 0 and 10"),
        ("rate_limit_per_minute", 1, 100_000, "INVALID_RATE_LIMIT", "rate_limit_per_minute must be positive and bounded"),
    ):
        if not lo <= nums[k] <= hi:
            raise SourceRegistryError(code, msg)
    policy.update(nums)
    pn, pv = _text(policy.get("parser_name")), _text(policy.get("parser_version"))
    if not pn or not pv or len(pn) > 128 or len(pv) > 64:
        raise SourceRegistryError("PARSER_PIN_REQUIRED", "parser_name and parser_version are required")
    policy["parser_name"], policy["parser_version"] = pn, pv
    rp = _text(policy.get("robots_policy")).lower()
    if rp not in {"respect", "ignore_with_review", "not_applicable"}:
        raise SourceRegistryError("INVALID_ROBOTS_POLICY", "robots_policy must be explicit")
    policy["robots_policy"] = rp
    retry = policy.get("retry_policy")
    if not isinstance(retry, dict):
        raise SourceRegistryError("INVALID_RETRY_POLICY", "retry_policy must be an object")
    try:
        ma = int(retry.get("max_attempts", 2))
    except (TypeError, ValueError) as exc:
        raise SourceRegistryError("INVALID_RETRY_POLICY", "retry_policy.max_attempts must be an integer") from exc
    if not 1 <= ma <= 3 or bool(retry.get("retry_4xx", False)):
        raise SourceRegistryError("RETRY_POLICY_FORBIDDEN", "retries must be bounded and 4xx retries are forbidden")
    policy["retry_policy"] = {"max_attempts": ma, "retry_4xx": False, "retry_5xx": bool(retry.get("retry_5xx", True))}
    return policy

def _policy_hash(policy: dict[str, Any]) -> str:
    return hashlib.sha256(_json_dumps(policy).encode("utf-8")).hexdigest()

def _tenant_for_user(user: dict[str, Any], requested: str | None = None, *, allow_all: bool = False) -> str | None:
    if not tenant_scope_is_enabled():
        return _text(requested) or None
    user_tenant, req = tenant_scope_for_user(user) or "tenant-default", _text(requested) or None
    if _text(user.get("role")) != "Administrator" and _text(user.get("role_profile")) != "System Administrator":
        if req and req != user_tenant:
            raise SourceRegistryError("TENANT_SCOPE_DENIED", "Request tenant is outside the authenticated tenant scope", status_code=403)
        return user_tenant
    return req or user_tenant or (None if allow_all else "tenant-default")

def _authorize(user: dict[str, Any], action: str, tenant_id: str | None) -> None:
    if not authorize_resource(user, "knowledge_source", action, tenant_id=tenant_id):
        raise SourceRegistryError("SOURCE_PERMISSION_DENIED", "Insufficient permission for this source operation", status_code=403)

def _table_columns(conn, table: str) -> set[str]:
    return {str(r[0]) for r in conn.execute("SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() AND table_name = ?", (table,)).fetchall()}

def _insert_dict(conn, table: str, values: dict[str, Any], *, filter_cols: bool = False) -> None:
    data = {k: v for k, v in values.items() if k in _table_columns(conn, table)} if filter_cols else values
    cols = list(data)
    conn.execute(f"INSERT INTO {table} ({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})", tuple(data[c] for c in cols))

def _update_doc_filtered(conn, fields: dict[str, Any], tenant_id: str, doc_id: str) -> None:
    cols = _table_columns(conn, "ai_document")
    filt = {k: v for k, v in fields.items() if k in cols}
    conn.execute(f"UPDATE ai_document SET {', '.join(f'{k} = ?' for k in filt)} WHERE tenant_id = ? AND id = ?", tuple(filt.values()) + (tenant_id, doc_id))

def _next_revision_no(conn, tenant_id: str, doc_id: str) -> int:
    row = conn.execute("SELECT COALESCE(MAX(revision_no), 0) + 1 FROM ai_document_revision WHERE tenant_id = ? AND document_id = ?", (tenant_id, doc_id)).fetchone()
    return max(1, int(row[0] or 1))

def _build_revision_row(*, id_value: str, tenant_id: str, document_id: str, revision_no: int, source: dict[str, Any], user: dict[str, Any], record_type: str, now: str, **overrides: Any) -> dict[str, Any]:
    base: dict[str, Any] = {
        "id": id_value, "tenant_id": tenant_id, "document_id": document_id, "revision_no": revision_no,
        "canonical_url": _text(source.get("canonical_url")), "source_kind": _text(source.get("source_kind")),
        "fetch_url": _text(source.get("canonical_url")), "content_hash": "", "normalized_content_hash": "",
        "original_content": "", "normalized_content": "", "metadata_json": _db_json({}),
        "source_metadata_json": _db_json(source.get("metadata") or {}), "fetch_metadata_json": _db_json({}),
        "parser_name": "", "parser_version": "", "cleaner_name": "", "cleaner_version": "", "mime_type": "",
        "byte_size": 0, "source_etag": "", "source_last_modified": "", "http_status": None, "fetched_at": now,
        "status": "observed", "lifecycle_status": "observed", "lifecycle_reason": "", "is_current": _pg_bool(False),
        "legacy_source_id": _text(source.get("id")), "legacy_source_version_id": "", "legacy_document_id": "",
        "legacy_document_version_id": "", "created_at": now, "created_by": _actor(user), "record_type": record_type,
        "observation_outcome": "", "detection_type": "none", "error_code": "", "replacement_url": "",
        "request_method": "GET", "checked_at": None, "source_observation_id": "", "legacy_action_id": "",
    }
    base.update(overrides)
    return base

def _knowledge_base_id(conn, tenant_id: str) -> str:
    for sql, params in (("SELECT id FROM ai_knowledge_base WHERE tenant_id = ? AND enabled = 1 ORDER BY created_at, id LIMIT 1", (tenant_id,)),
                        ("SELECT id FROM ai_knowledge_base ORDER BY created_at, id LIMIT 1", ())):
        if row := conn.execute(sql, params).fetchone():
            return _text(row[0])
    kb_id, now = "kb_" + uuid.uuid4().hex[:12], _now()
    _insert_dict(conn, "ai_knowledge_base", {"id": kb_id, "name": "Default KB", "description": "Enterprise network knowledge base", "enabled": 1, "created_by": "system", "tenant_id": tenant_id, "acl_json": _db_json({}), "created_at": now}, filter_cols=True)
    return kb_id

def _source_row(conn, source_id: str, user: dict[str, Any], *, tenant_id: str | None = None) -> dict[str, Any] | None:
    scoped, sid = _tenant_for_user(user, tenant_id), _text(source_id)
    where, params = (["d.tenant_id = ?", "d.id = ?"], [scoped, sid]) if scoped else (["d.id = ?"], [sid])
    if row := conn.execute("SELECT d.* FROM ai_document d WHERE " + " AND ".join(where) + " LIMIT 1", tuple(params)).fetchone():
        return _row_dict(row)
    l_where, l_params = (["legacy_source_id = ?", "tenant_id = ?"], [sid, scoped]) if scoped else (["legacy_source_id = ?"], [sid])
    matches = conn.execute("SELECT DISTINCT tenant_id, document_id FROM ai_document_revision WHERE " + " AND ".join(l_where) + " ORDER BY tenant_id, document_id LIMIT 2", tuple(l_params)).fetchall()
    if len(matches) == 1:
        lt, did = _text(matches[0][0]), _text(matches[0][1])
        dw, dp = (["id = ?", "tenant_id = ?"], [did, lt]) if lt else (["id = ?"], [did])
        if row := conn.execute("SELECT * FROM ai_document WHERE " + " AND ".join(dw), tuple(dp)).fetchone():
            return _row_dict(row)
    return None

def _decode_source(row: dict[str, Any]) -> dict[str, Any]:
    md = _json_load(row.get("metadata_json"), {})
    md = md if isinstance(md, dict) else {}
    try:
        policy = _normalize_policy(md.get("collection_policy"))
    except SourceRegistryError:
        policy = copy.deepcopy(_DEFAULT_COLLECTION_POLICY)
    curl = _text(row.get("canonical_url")) or _text(row.get("source"))
    sk = _text(row.get("source_kind")) or _text(md.get("source_kind")) or _text(row.get("knowledge_source_type"))
    st = _text(row.get("knowledge_source_type"))
    st = "official_vendor" if st == "official_url" else (st or "internal")
    res = dict(row)
    res.pop("metadata_json", None)
    res.update({
        "id": _text(row.get("id")), "tenant_id": _text(row.get("tenant_id")) or "tenant-default",
        "source_type": st, "source_kind": sk, "canonical_url": curl,
        "allowed_host": _text(urlsplit(curl).hostname).lower(), "allowed_scheme": "https", "allowed_port": 443,
        "host_match_mode": "exact", "trust_level": _text(row.get("source_trust_level")) or "internal",
        "collection_policy": policy, "metadata": md, "validation": _json_load(md.get("validation"), {}),
        "validation_status": _text(row.get("source_validation_status")) or "unvalidated",
        "fetch_enabled": _text(row.get("status")) == "active" and _text(row.get("source_validation_status")) == "valid",
        "policy_version": int(md.get("policy_version") or 1), "policy_hash": _policy_hash(policy),
        "status": _text(row.get("status")) or "draft", "source_document_id": _text(row.get("id")),
    })
    return res

def _decode_registry(row: Any) -> dict[str, Any] | None:
    return _decode_source(_row_dict(row) or {}) if row else None

def _get_source(source_id: str, user: dict[str, Any], *, tenant_id: str | None = None) -> dict[str, Any]:
    with _db() as conn:
        row = _source_row(conn, source_id, user, tenant_id=tenant_id)
        if not row:
            raise SourceRegistryError("SOURCE_NOT_FOUND", "Source was not found", status_code=404)
        return _decode_source(row)

def _audit(*, event_type: str, user: dict[str, Any], source: dict[str, Any], before: dict[str, Any] | None = None, after: dict[str, Any] | None = None, details: dict[str, Any] | None = None, conn=None) -> None:
    try:
        log_audit_event(
            event_type=event_type, category="knowledge_source", severity="info", status="success",
            summary=f"Knowledge source {event_type}", actor_id=_actor(user), actor_username=_text(user.get("username")) or "system",
            actor_role=_text(user.get("role")) or "system", target_type="knowledge_source",
            target_id=_text(source.get("id")), target_name=_text(source.get("name")), before=before, after=after, details=details or {}, conn=conn,
        )
    except Exception:
        return

def _official_match(source: dict[str, Any]) -> tuple[bool, list[str], dict[str, Any] | None]:
    parts = urlsplit(_text(source.get("canonical_url")))
    host, path = _text(parts.hostname).lower().rstrip("."), parts.path or "/"
    entries, reasons = _load_official_allowlist().get(host, []), []
    for e in entries:
        prefixes = [p for p in e.get("path_prefixes") or [] if p]
        path_ok = not prefixes or any(path == p or path.startswith(p.rstrip("/") + "/") for p in prefixes)
        kind_ok = not e.get("allowed_source_kinds") or _text(source.get("source_kind")) in e["allowed_source_kinds"]
        if path_ok and kind_ok:
            return True, [], e
        if not path_ok:
            reasons.append("path_outside_allowlist")
        if not kind_ok:
            reasons.append("source_kind_not_allowed")
    if not entries:
        reasons.append("host_not_allowlisted")
    return False, sorted(set(reasons)), None

def validate_official_url_input(url: Any, *, source_kind: Any = "official_url", metadata: dict[str, Any] | None = None) -> dict[str, Any]:
    canonical, host, port, path = _canonicalize_url(url)
    kind = _text(source_kind).lower() or "official_url"
    if kind not in _OFFICIAL_KINDS:
        raise SourceRegistryError("UNKNOWN_SOURCE_KIND", "source_kind is not an official source kind")
    match, reasons, entry = _official_match({"canonical_url": canonical, "source_kind": kind, "metadata": metadata or {}})
    return {"valid": bool(match), "canonical_url": canonical, "host": host, "port": port, "path": path, "source_kind": kind, "matched_catalog": entry or {}, "reasons": reasons, "error_code": "" if match else "OFFICIAL_SOURCE_NOT_ALLOWLISTED"}

def create_source(payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    now = _now()
    source_type, source_kind = _normalize_type(payload.get("source_type"), payload.get("source_kind"))
    canonical_url = _canonicalize_url(payload.get("canonical_url"))[0]
    metadata = _normalize_metadata(payload.get("metadata"), user=user, source_type=source_type, now=now)
    metadata.update({"collection_policy": _normalize_policy(payload.get("collection_policy")), "source_kind": source_kind, "policy_version": 1})
    tenant_id = tenant_id_for_write(user=user)
    _authorize(user, "create", tenant_id)
    with _db() as conn:
        try:
            if conn.execute("SELECT id FROM ai_document WHERE tenant_id = ? AND (canonical_url = ? OR source = ?) ORDER BY created_at, id LIMIT 1", (tenant_id, canonical_url, canonical_url)).fetchone():
                raise SourceRegistryError("SOURCE_URL_CONFLICT", "A source with this canonical URL already exists", status_code=409)
            source_id = "src-" + uuid.uuid4().hex
            values = {
                "id": source_id, "knowledge_base_id": _knowledge_base_id(conn, tenant_id),
                "name": _text(payload.get("name")) or canonical_url, "source": canonical_url,
                "vendor": _text(metadata.get("vendor")) or "all", "platform": _text(metadata.get("platform_code")) or "all",
                "version": _text((metadata.get("version_scope") or {}).get("primary")) if isinstance(metadata.get("version_scope"), dict) else "",
                "status": "draft", "created_at": now, "updated_at": now, "tenant_id": tenant_id, "acl_json": _db_json({}),
                "source_trust_level": _text(payload.get("trust_level")) or ("official" if source_kind in _OFFICIAL_KINDS else "internal"),
                "knowledge_source_type": "official_url" if source_kind in _OFFICIAL_KINDS else source_type,
                "metadata_json": _db_json(metadata), "ingestion_status": "source_only", "canonical_url": canonical_url,
                "source_kind": source_kind, "source_validation_status": "unvalidated", "lifecycle_status": "draft",
                "lifecycle_revision": 0, "lifecycle_changed_by": _actor(user),
            }
            _insert_dict(conn, "ai_document", values, filter_cols=True)
            conn.commit()
            result = _decode_source(_row_dict(conn.execute("SELECT * FROM ai_document WHERE id = ?", (source_id,)).fetchone()) or values)
        except SourceRegistryError:
            conn.rollback()
            raise
    _audit(event_type="source_created", user=user, source=result, after={"status": result.get("status"), "canonical_url": result.get("canonical_url")})
    return result

def list_sources(user: dict[str, Any], *, status: str = "all", tenant_id: str | None = None) -> list[dict[str, Any]]:
    scoped = _tenant_for_user(user, tenant_id, allow_all=True)
    _authorize(user, "read", scoped)
    with _db() as conn:
        clauses, params = ["(d.canonical_url <> '' OR d.source <> '')"], []
        if scoped:
            clauses.append("d.tenant_id = ?"); params.append(scoped)
        if status and status != "all":
            clauses.append("d.status = ?"); params.append(status)
        rows = conn.execute("SELECT d.* FROM ai_document d WHERE " + " AND ".join(clauses) + " ORDER BY d.updated_at DESC, d.id", tuple(params)).fetchall()
        results, seen = [], set()
        for row in rows:
            item = _decode_source(_row_dict(row) or {})
            key = (str(item.get("tenant_id") or ""), str(item.get("canonical_url") or ""))
            if key[1] and key in seen:
                continue
            if key[1]:
                seen.add(key)
            results.append(item)
        return results

def get_source(source_id: str, user: dict[str, Any], *, tenant_id: str | None = None) -> dict[str, Any]:
    return _get_source(source_id, user, tenant_id=tenant_id)

def update_source(source_id: str, payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    source = get_source(source_id, user)
    tid, sid, now = _text(source.get("tenant_id")), _text(source_id), _now()
    _authorize(user, "update", tid)
    md = _normalize_metadata(payload.get("metadata"), user=user, source_type=_text(source.get("source_type")), now=now) if payload.get("metadata") is not None else copy.deepcopy(source.get("metadata") or {})
    policy_changed = payload.get("collection_policy") is not None
    if policy_changed:
        md["collection_policy"] = _normalize_policy(payload.get("collection_policy"))
    curl = _text(source.get("canonical_url"))
    with _db() as conn:
        if payload.get("canonical_url") is not None:
            curl = _canonicalize_url(payload.get("canonical_url"))[0]
            if conn.execute("SELECT 1 FROM ai_document WHERE tenant_id = ? AND canonical_url = ? AND id <> ? LIMIT 1", (tid, curl, sid)).fetchone():
                raise SourceRegistryError("SOURCE_URL_CONFLICT", "A source with this canonical URL already exists", status_code=409)
        dirty = policy_changed or payload.get("canonical_url") is not None or payload.get("metadata") is not None
        if dirty:
            md["policy_version"] = int(md.get("policy_version") or 1) + 1
        _update_doc_filtered(conn, {
            "canonical_url": curl, "source": curl,
            "name": _text(payload.get("name")) if payload.get("name") is not None else source.get("name"),
            "source_trust_level": _text(payload.get("trust_level")) if payload.get("trust_level") is not None else source.get("trust_level"),
            "metadata_json": _db_json(md), "source_validation_status": "unvalidated" if dirty else source.get("validation_status"),
            "status": "disabled" if dirty else source.get("status"), "updated_at": now,
            "lifecycle_reason": "source policy or URL changed" if (policy_changed or payload.get("canonical_url") is not None) else source.get("lifecycle_reason"),
        }, tid, sid)
        conn.commit()
        result = _decode_source(_row_dict(conn.execute("SELECT * FROM ai_document WHERE tenant_id = ? AND id = ?", (tid, sid)).fetchone()) or {})
    _audit(event_type="source_updated", user=user, source=result, after={"status": result.get("status"), "validation_status": result.get("validation_status")})
    return result

def validate_source(source_id: str, user: dict[str, Any]) -> dict[str, Any]:
    source = get_source(source_id, user)
    tid = _text(source.get("tenant_id"))
    _authorize(user, "read", tid)
    if _text(source.get("source_kind")) in _OFFICIAL_KINDS:
        valid, reasons, match = _official_match(source)
        result = {"valid": bool(valid), "canonical_url": _text(source.get("canonical_url")), "source_kind": _text(source.get("source_kind")), "matched_catalog": match or {}, "reasons": reasons, "error_code": "" if valid else "OFFICIAL_SOURCE_NOT_ALLOWLISTED"}
    else:
        result = {"valid": True, "canonical_url": _text(source.get("canonical_url")), "source_kind": _text(source.get("source_kind")), "matched_catalog": {}, "reasons": [], "error_code": ""}
    with _db() as conn:
        md = {**copy.deepcopy(source.get("metadata") or {}), "validation": result}
        conn.execute("UPDATE ai_document SET source_validation_status = ?, metadata_json = ?, updated_at = ? WHERE tenant_id = ? AND id = ?", ("valid" if result["valid"] else "invalid", _db_json(md), _now(), tid, _text(source_id)))
        conn.commit()
    return result

def _set_source_state(source_id: str, user: dict[str, Any], *, status: str, lifecycle_status: str, reason: str | None = None, metadata_patch: dict[str, Any] | None = None, validate_first: bool = False) -> dict[str, Any]:
    source = get_source(source_id, user)
    tid, sid = _text(source.get("tenant_id")), _text(source_id)
    _authorize(user, "update", tid)
    if validate_first and not (val := validate_source(source_id, user)).get("valid"):
        raise SourceRegistryError("SOURCE_VALIDATION_FAILED", "Source validation failed", status_code=409, details=val)
    now = _now()
    sets, params = ["status = ?", "lifecycle_status = ?", "lifecycle_changed_at = ?", "lifecycle_changed_by = ?", "updated_at = ?"], [status, lifecycle_status, now, _actor(user), now]
    if reason is not None:
        sets.append("lifecycle_reason = ?"); params.append(_text(reason))
    if metadata_patch is not None:
        md = copy.deepcopy(source.get("metadata") or {}); md.update(metadata_patch)
        sets.append("metadata_json = ?"); params.append(_db_json(md))
    with _db() as conn:
        conn.execute(f"UPDATE ai_document SET {', '.join(sets)} WHERE tenant_id = ? AND id = ?", tuple(params) + (tid, sid))
        conn.commit()
        return _decode_source(_row_dict(conn.execute("SELECT * FROM ai_document WHERE tenant_id = ? AND id = ?", (tid, sid)).fetchone()) or {})

def enable_source(source_id: str, user: dict[str, Any]) -> dict[str, Any]:
    return _set_source_state(source_id, user, status="active", lifecycle_status="published", validate_first=True)

def disable_source(source_id: str, user: dict[str, Any], *, reason: str = "") -> dict[str, Any]:
    return _set_source_state(source_id, user, status="disabled", lifecycle_status="disabled", reason=reason)

def quarantine_source_for_change(source_id: str, user: dict[str, Any], *, detection_type: str, reason_code: str, replacement_url: str = "", refresh_observation_id: str = "") -> dict[str, Any]:
    return _set_source_state(source_id, user, status="quarantined", lifecycle_status="quarantined", reason=reason_code, metadata_patch={"last_change_detection": {"detection_type": _text(detection_type), "reason_code": _text(reason_code), "replacement_url": _text(replacement_url), "observation_id": _text(refresh_observation_id)}})

def delete_source(source_id: str, user: dict[str, Any], *, reason: str = "") -> dict[str, Any]:
    return disable_source(source_id, user, reason=reason or "deleted")

def _source_revision_rows(conn, source: dict[str, Any]) -> list[dict[str, Any]]:
    params = (_text(source.get("tenant_id")), _text(source.get("source_document_id") or source.get("id")))
    rows = conn.execute("SELECT * FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type = 'source_version' ORDER BY revision_no DESC, created_at DESC, id DESC", params).fetchall()
    if not rows:
        rows = conn.execute("SELECT * FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type = 'document_revision' AND legacy_source_version_id <> '' ORDER BY revision_no DESC, created_at DESC, id DESC", params).fetchall()
    return [_row_dict(r) or {} for r in rows]

def _decode_revision(row: dict[str, Any], source: dict[str, Any]) -> dict[str, Any]:
    fm, mf = _json_load(row.get("fetch_metadata_json"), {}), _json_load(row.get("metadata_json"), {})
    mf = mf if isinstance(mf, dict) else {}
    sm = mf.get("source_manifest") if isinstance(mf.get("source_manifest"), dict) else {}
    rm = sm.get("raw_content") if isinstance(sm.get("raw_content"), dict) else {}
    rec_type = _text(row.get("record_type"))
    raw_storage = _text(rm.get("storage")) or ("hash_only_memory_boundary" if rec_type == "source_version" else "v1_document_revision")
    v_key = "source_version_no" if rec_type == "source_version" else "document_version_no"
    orig_c, raw_ref = _text(row.get("original_content")), _text(row.get("source_raw_content_ref"))
    return {
        "id": _text(row.get("id")), "source_version_id": _text(row.get("id")),
        "source_registry_id": _text(row.get("legacy_source_id")) or _text(source.get("id")),
        "document_id": _text(row.get("document_id")), "tenant_id": _text(row.get("tenant_id")),
        "version_no": int(mf.get(v_key, row.get("revision_no") or 1) or row.get("revision_no") or 1),
        "fetched_at": row.get("fetched_at"), "content_hash": _text(row.get("content_hash")), "byte_size": int(row.get("byte_size") or 0),
        "parser_name": _text(row.get("parser_name")), "parser_version": _text(row.get("parser_version")),
        "source_etag": _text(row.get("source_etag")), "source_last_modified": _text(row.get("source_last_modified")),
        "fetch_url": _text(row.get("fetch_url")), "response_content_type": _text(row.get("mime_type")),
        "http_status": row.get("http_status"), "raw_content_ref": raw_ref, "raw_content_storage": raw_storage,
        "verified_at": None, "verification_method": _text(fm.get("verification_method")),
        "error_code": _text(row.get("error_code")), "metadata": mf, "status": _text(row.get("status")) or "fetched",
        "original_content": orig_c, "original_content_ref": raw_ref or (f"source-version://{_text(row.get('legacy_source_version_id') or row.get('id'))}" if not orig_c else ""),
        "normalized_content": _text(row.get("normalized_content")), "normalized_content_hash": _text(row.get("normalized_content_hash")),
        "supersedes_version_id": _text(mf.get("supersedes_version_id")), "created_at": row.get("created_at"), "updated_at": row.get("created_at"),
    }

def record_source_version(source_id: str, payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    source = get_source(source_id, user)
    tid, sdoc_id = _text(source.get("tenant_id")), _text(source.get("source_document_id"))
    _authorize(user, "create", tid)
    if _text(source.get("status")) != "active":
        raise SourceRegistryError("SOURCE_NOT_ACTIVE", "Source must be active before recording a version", status_code=409)
    if not source.get("fetch_enabled"):
        raise SourceRegistryError("SOURCE_NOT_VALIDATED", "Source must pass validation before recording a version", status_code=409)
    content = payload.get("content")
    cbytes = content.encode("utf-8") if isinstance(content, str) else bytes(content) if isinstance(content, (bytes, bytearray, memoryview)) else None
    comp_hash = hashlib.sha256(cbytes).hexdigest() if cbytes is not None else ""
    chash = _text(payload.get("content_hash")).lower() or comp_hash
    if not chash or not _SHA256_RE.fullmatch(chash):
        raise SourceRegistryError("INVALID_CONTENT_HASH", "content_hash must be a lowercase SHA-256 digest")
    if cbytes is not None and comp_hash != chash:
        raise SourceRegistryError("CONTENT_HASH_MISMATCH", "content_hash does not match content")
    bsize = int(payload.get("byte_size") if payload.get("byte_size") is not None else len(cbytes or b""))
    if not 0 <= bsize <= 100_000_000:
        raise SourceRegistryError("INVALID_BYTE_SIZE", "byte_size is outside the allowed range")
    if cbytes is not None and bsize != len(cbytes):
        raise SourceRegistryError("CONTENT_SIZE_MISMATCH", "byte_size does not match content")
    pn, pv = _text(payload.get("parser_name")), _text(payload.get("parser_version"))
    if not pn or not pv:
        raise SourceRegistryError("PARSER_PIN_REQUIRED", "parser_name and parser_version are required")
    fetched_at = _text(payload.get("fetched_at")) or _now()
    try:
        manifest = build_source_version_manifest(
            source, content_hash=chash, byte_size=bsize, fetched_at=fetched_at, parser_name=pn, parser_version=pv,
            fetch_url=_text(payload.get("fetch_url")) or _text(source.get("canonical_url")), source_etag=_text(payload.get("source_etag")),
            source_last_modified=_text(payload.get("source_last_modified")), response_content_type=_text(payload.get("response_content_type")),
            http_status=payload.get("http_status"), raw_content_ref=_text(payload.get("raw_content_ref")),
            raw_content_storage=_text(payload.get("raw_content_storage")), verification_method=_text(payload.get("verification_method")),
            status=_text(payload.get("status")) or "fetched",
        )
    except SourceVersionManifestError as exc:
        raise SourceRegistryError(exc.code, exc.message, details=exc.details) from exc
    with _db() as conn:
        try:
            existing = conn.execute(
                "SELECT * FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND content_hash = ? "
                "AND (record_type = 'source_version' OR (record_type = 'document_revision' AND legacy_source_version_id <> '')) "
                "ORDER BY CASE WHEN record_type = 'source_version' THEN 0 ELSE 1 END, revision_no DESC, created_at DESC, id DESC LIMIT 1",
                (tid, sdoc_id, chash),
            ).fetchone()
            if existing:
                res = _decode_revision(_row_dict(existing) or {}, source)
                res.update(deduplicated=True, idempotency={"decision": "replay_same_url_same_content", "replayed": True})
                return res
            rev_no = _next_revision_no(conn, tid, sdoc_id)
            rev_id = "v1rev-" + hashlib.sha256(f"{source_id}:{chash}:{pv}".encode("utf-8")).hexdigest()[:32]
            md = copy.deepcopy(payload.get("metadata")) if isinstance(payload.get("metadata"), dict) else {}
            sv_cnt = conn.execute("SELECT COUNT(*) + 1 FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type = 'source_version'", (tid, sdoc_id)).fetchone()
            md.update(source_version_no=max(1, int(sv_cnt[0] or 1)), source_manifest=manifest)
            revision = _build_revision_row(
                id_value=rev_id, tenant_id=tid, document_id=sdoc_id, revision_no=rev_no, source=source, user=user, record_type="source_version", now=fetched_at,
                fetch_url=_text(payload.get("fetch_url")) or _text(source.get("canonical_url")), content_hash=chash, normalized_content_hash=chash,
                metadata_json=_db_json(md), fetch_metadata_json=_db_json({"verification_method": _text(payload.get("verification_method")), "redirect_chain": md.get("redirect_chain", []), "resolved_addresses": md.get("resolved_addresses", [])}),
                parser_name=pn, parser_version=pv, mime_type=_text(payload.get("response_content_type")), byte_size=bsize,
                source_etag=_text(payload.get("source_etag")), source_last_modified=_text(payload.get("source_last_modified")),
                http_status=payload.get("http_status"), status=_text(payload.get("status")) or "fetched",
                lifecycle_status="published", is_current=_pg_bool(True), error_code=_text(payload.get("error_code")),
            )
            conn.execute("UPDATE ai_document_revision SET is_current = ? WHERE tenant_id = ? AND document_id = ? AND record_type = 'source_version'", (_pg_bool(False), tid, sdoc_id))
            _insert_dict(conn, "ai_document_revision", revision)
            md_src = {**copy.deepcopy(source.get("metadata") or {}), "last_version_id": rev_id}
            conn.execute(
                "UPDATE ai_document SET source_content_hash = ?, source_fetched_at = ?, source_etag = ?, source_last_modified = ?, source_http_status = ?, source_byte_size = ?, source_parser_name = ?, source_parser_version = ?, source_raw_content_ref = ?, metadata_json = ?, updated_at = ? WHERE tenant_id = ? AND id = ?",
                (chash, fetched_at, _text(payload.get("source_etag")), _text(payload.get("source_last_modified")), payload.get("http_status"), bsize, pn, pv, _text(payload.get("raw_content_ref")), _db_json(md_src), _now(), tid, sdoc_id),
            )
            conn.commit()
            res = _decode_revision(revision, source)
            res.update(deduplicated=False, idempotency={"decision": "new_version", "replayed": False})
            return res
        except SourceRegistryError:
            conn.rollback()
            raise

def list_source_versions(source_id: str, user: dict[str, Any]) -> list[dict[str, Any]]:
    source = get_source(source_id, user)
    with _db() as conn:
        return [_decode_revision(r, source) for r in _source_revision_rows(conn, source)]

def _decode_document_row(row: dict[str, Any]) -> dict[str, Any]:
    res = dict(row)
    res["metadata"] = _json_load(res.pop("metadata_json", None), {})
    res["acl"] = _json_load(res.pop("acl_json", None), {})
    res.setdefault("document_id", res.get("id"))
    res.setdefault("lifecycle_status", res.get("status") or "draft")
    return res

def _find_compatible_merge_candidate(conn, *, tenant_id: str, source_document_id: str, content_hash: str, parser_name: str, parser_version: str, document_kind: str) -> tuple[dict[str, Any], dict[str, Any]] | None:
    rows = conn.execute(
        "SELECT r.*, d.id AS owner_id, d.status AS owner_status, d.lifecycle_status AS owner_lifecycle, d.knowledge_source_type "
        "FROM ai_document_revision r JOIN ai_document d ON d.tenant_id = r.tenant_id AND d.id = r.document_id "
        "WHERE r.tenant_id = ? AND r.record_type = 'document_revision' AND r.document_id <> ? AND r.content_hash = ? ORDER BY r.created_at ASC, r.id ASC",
        (tenant_id, source_document_id, content_hash),
    ).fetchall()
    blocked = {"disabled", "quarantined", "deleted", "purged"}
    for raw in rows:
        row = _row_dict(raw) or {}
        if _text(row.get("owner_lifecycle") or row.get("owner_status")).lower() in blocked or _text(row.get("lifecycle_status") or row.get("status")).lower() in blocked:
            continue
        if _text(row.get("parser_name")) != parser_name or _text(row.get("parser_version")) != parser_version:
            continue
        rmd = _json_load(row.get("metadata_json"), {})
        if not isinstance(rmd, dict) or _text(rmd.get("document_kind")) != document_kind:
            continue
        return {"id": _text(row.get("owner_id")), "tenant_id": tenant_id, "status": _text(row.get("owner_status")), "lifecycle_status": _text(row.get("owner_lifecycle")), "knowledge_source_type": _text(row.get("knowledge_source_type"))}, row
    return None

def _record_document_source_link(conn, *, tenant_id: str, document: dict[str, Any], version: dict[str, Any], source: dict[str, Any], source_version: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    sid, svid, did = _text(source.get("id")), _text(source_version.get("id")), _text(document.get("id"))
    existing = _row_dict(conn.execute("SELECT * FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type = 'document_source_link' AND legacy_source_id = ? AND legacy_source_version_id = ? LIMIT 1", (tenant_id, did, sid, svid)).fetchone())
    if existing:
        lmd = _json_load(existing.get("metadata_json"), {})
        lmd = lmd if isinstance(lmd, dict) else {}
        lmd["observation_count"] = int(lmd.get("observation_count") or 0) + 1
        conn.execute("UPDATE ai_document_revision SET metadata_json = ?, checked_at = ?, created_by = ? WHERE tenant_id = ? AND id = ?", (_db_json(lmd), _now(), _actor(user), tenant_id, _text(existing.get("id"))))
        return _row_dict(conn.execute("SELECT * FROM ai_document_revision WHERE tenant_id = ? AND id = ?", (tenant_id, _text(existing.get("id")))).fetchone()) or existing
    now = _now()
    values = _build_revision_row(
        id_value="v1link-" + hashlib.sha256(f"{tenant_id}:{did}:{sid}:{svid}".encode("utf-8")).hexdigest()[:32],
        tenant_id=tenant_id, document_id=did, revision_no=_next_revision_no(conn, tenant_id, did), source=source, user=user, record_type="document_source_link", now=now,
        fetch_url=_text(source_version.get("fetch_url")),
        metadata_json=_db_json({"canonical_url": _text(source.get("canonical_url")), "content_hash": _text(version.get("content_hash")), "document_version_id": _text(version.get("id")), "observation_count": 1}),
        parser_name=_text(source_version.get("parser_name")), parser_version=_text(source_version.get("parser_version")),
        mime_type=_text(source_version.get("response_content_type")), byte_size=int(source_version.get("byte_size") or 0),
        source_etag=_text(source_version.get("source_etag")), source_last_modified=_text(source_version.get("source_last_modified")),
        http_status=source_version.get("http_status"), fetched_at=source_version.get("fetched_at") or now,
        lifecycle_reason="same-content-source-merge", legacy_source_version_id=svid,
        legacy_document_id=_text(source.get("source_document_id")), legacy_document_version_id=_text(version.get("id")),
        observation_outcome="merged", checked_at=now,
    )
    _insert_dict(conn, "ai_document_revision", values)
    return values

def record_document_revision(document_id: str, source: dict[str, Any], source_version: dict[str, Any], user: dict[str, Any], *, metadata: dict[str, Any] | None = None, original_content: str | bytes | None = None, normalized_content: str | None = None, cleaner_name: str = "", cleaner_version: str = "", document_kind: str = "official_manual") -> dict[str, Any]:
    source_id = _text(source.get("id"))
    if not source_id:
        raise SourceRegistryError("SOURCE_REQUIRED", "A source is required", status_code=400)
    resolved_source = get_source(source_id, user)
    tid = _text(resolved_source.get("tenant_id"))
    if (su := _text(source.get("canonical_url") or source.get("source"))) and su != _text(resolved_source.get("canonical_url") or resolved_source.get("source")):
        raise SourceRegistryError("DOCUMENT_SOURCE_FACT_MISMATCH", "document source URL does not match the registered source", status_code=409)
    if (sk := _text(source.get("source_kind"))) and (ask := _text(resolved_source.get("source_kind"))) and sk != ask:
        raise SourceRegistryError("DOCUMENT_SOURCE_FACT_MISMATCH", "document source kind does not match the registered source", status_code=409)
    target_id = _text(document_id)
    if not target_id:
        raise SourceRegistryError("DOCUMENT_REQUIRED", "A document is required", status_code=400)
    sdoc_id = _text(resolved_source.get("source_document_id") or resolved_source.get("id"))
    is_src_id = target_id == sdoc_id
    if isinstance(original_content, bytes):
        try:
            orig_text = original_content.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise SourceRegistryError("DOCUMENT_CONTENT_INVALID", "original_content must be UTF-8") from exc
    else:
        orig_text = _text(source_version.get("original_content")) if original_content is None else str(original_content)
    norm_text = str(normalized_content if normalized_content is not None else source_version.get("normalized_content") or "")
    shash = _text(source_version.get("content_hash")).lower() or (hashlib.sha256(orig_text.encode("utf-8")).hexdigest() if orig_text else "")
    if not _SHA256_RE.fullmatch(shash):
        raise SourceRegistryError("INVALID_CONTENT_HASH", "source version content_hash is invalid")
    if original_content is not None:
        if hashlib.sha256(orig_text.encode("utf-8")).hexdigest() != shash:
            raise SourceRegistryError("DOCUMENT_HASH_MISMATCH", "original_content does not match source content hash", status_code=409)
        if int(source_version.get("byte_size") or 0) != len(orig_text.encode("utf-8")):
            raise SourceRegistryError("DOCUMENT_BYTE_SIZE_MISMATCH", "original_content does not match source byte_size", status_code=409)
    nhash = hashlib.sha256(norm_text.encode("utf-8")).hexdigest() if norm_text else ""
    src_md = resolved_source.get("metadata") if isinstance(resolved_source.get("metadata"), dict) else {}
    merged_md = {**copy.deepcopy(src_md), **(copy.deepcopy(metadata) if isinstance(metadata, dict) else {}), "source_registry_id": source_id, "source_version_id": _text(source_version.get("id"))}
    dk = _text(document_kind) or "official_manual"
    merged_md.setdefault("document_kind", dk)
    now = _now()
    with _db() as conn:
        try:
            target = _row_dict(conn.execute("SELECT * FROM ai_document WHERE tenant_id = ? AND id = ?", (tid, target_id)).fetchone())
            if not target:
                raise SourceRegistryError("DOCUMENT_NOT_FOUND", "Document was not found", status_code=404)
            if sv_id := _text(source_version.get("id") or source_version.get("source_version_id")):
                auth_v = _row_dict(conn.execute("SELECT * FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND id = ? LIMIT 1", (tid, sdoc_id, sv_id)).fetchone())
                if not auth_v:
                    raise SourceRegistryError("DOCUMENT_SOURCE_FACT_MISMATCH", "document source version is not registered", status_code=409)
                if shash != _text(auth_v.get("content_hash")):
                    raise SourceRegistryError("DOCUMENT_SOURCE_FACT_MISMATCH", "document source version hash does not match the registered fact", status_code=409)
                if source_version.get("byte_size") is not None and int(source_version.get("byte_size") or 0) != int(auth_v.get("byte_size") or 0):
                    raise SourceRegistryError("DOCUMENT_SOURCE_FACT_MISMATCH", "document source version size does not match the registered fact", status_code=409)
            if is_src_id and (mc := _find_compatible_merge_candidate(conn, tenant_id=tid, source_document_id=sdoc_id, content_hash=shash, parser_name=_text(source_version.get("parser_name")), parser_version=_text(source_version.get("parser_version")), document_kind=dk)):
                cand_doc, cand_ver = mc
                cand_row = _row_dict(conn.execute("SELECT * FROM ai_document WHERE tenant_id = ? AND id = ?", (tid, _text(cand_doc.get("id")))).fetchone()) or cand_doc
                link = _record_document_source_link(conn, tenant_id=tid, document=cand_row, version=cand_ver, source=resolved_source, source_version=source_version, user=user)
                conn.execute("UPDATE ai_document SET lifecycle_status = 'draft', lifecycle_reason = ?, lifecycle_changed_at = ?, lifecycle_changed_by = ?, updated_at = ? WHERE tenant_id = ? AND id = ?", ("awaiting_publication", now, _actor(user), now, tid, sdoc_id))
                conn.commit()
                dv = {**_decode_revision(cand_ver, resolved_source), "document_kind": dk}
                return {"decision": "merge_same_content_different_source", "replayed": True, "merged": True, "changed": False, "document": _decode_document_row(cand_row), "document_version": dv, "source_observation": _decode_observation(link)}
            existing = _row_dict(conn.execute("SELECT * FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type = 'document_revision' AND content_hash = ? LIMIT 1", (tid, target_id, shash)).fetchone())
            if existing:
                rev_id = _text(existing.get("id"))
                ex_lc, ex_st = ("draft", "draft") if is_src_id else (_text(existing.get("lifecycle_status")) or "published", _text(existing.get("status")) or "published")
                conn.execute(
                    "UPDATE ai_document_revision SET normalized_content = ?, normalized_content_hash = ?, original_content = CASE WHEN ? <> '' THEN ? ELSE original_content END, metadata_json = ?, cleaner_name = ?, cleaner_version = ?, lifecycle_status = ?, status = ?, is_current = ?, created_by = COALESCE(NULLIF(created_by, ''), ?), fetched_at = COALESCE(fetched_at, ?), source_kind = COALESCE(NULLIF(source_kind, ''), ?) WHERE tenant_id = ? AND id = ?",
                    (norm_text, nhash, orig_text, orig_text, _db_json(merged_md), _text(cleaner_name), _text(cleaner_version), ex_lc, ex_st, _pg_bool(True), _actor(user), source_version.get("fetched_at") or now, _text(resolved_source.get("source_kind")), tid, rev_id),
                )
                revision = _row_dict(conn.execute("SELECT * FROM ai_document_revision WHERE tenant_id = ? AND id = ?", (tid, rev_id)).fetchone()) or existing
                decision, replayed = "replay_same_document_content", True
            else:
                prev_row = conn.execute("SELECT id FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type = 'document_revision' AND is_current = ? ORDER BY revision_no DESC, created_at DESC, id DESC LIMIT 1", (tid, target_id, _pg_bool(True))).fetchone()
                conn.execute("UPDATE ai_document_revision SET is_current = ? WHERE tenant_id = ? AND document_id = ? AND record_type = 'document_revision'", (_pg_bool(False), tid, target_id))
                rev_no = _next_revision_no(conn, tid, target_id)
                rev_id = "v1docrev-" + hashlib.sha256(f"{target_id}:{shash}:{rev_no}".encode("utf-8")).hexdigest()[:32]
                dv_cnt = conn.execute("SELECT COUNT(*) + 1 FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type = 'document_revision'", (tid, target_id)).fetchone()
                merged_md["document_version_no"] = max(1, int(dv_cnt[0] or 1))
                if prev_row and _text(prev_row[0]):
                    merged_md["supersedes_version_id"] = _text(prev_row[0])
                fmd = {"verification_method": _text(source_version.get("verification_method")), "source_version_id": _text(source_version.get("id")), "redirect_chain": (source_version.get("metadata") or {}).get("redirect_chain", []) if isinstance(source_version.get("metadata"), dict) else []}
                st_val = "draft" if is_src_id else "published"
                revision = _build_revision_row(
                    id_value=rev_id, tenant_id=tid, document_id=target_id, revision_no=rev_no, source=resolved_source, user=user, record_type="document_revision", now=now,
                    fetch_url=_text(source_version.get("fetch_url")) or _text(resolved_source.get("canonical_url")), content_hash=shash, normalized_content_hash=nhash,
                    original_content=orig_text, normalized_content=norm_text, metadata_json=_db_json(merged_md), fetch_metadata_json=_db_json(fmd),
                    parser_name=_text(source_version.get("parser_name")), parser_version=_text(source_version.get("parser_version")),
                    cleaner_name=_text(cleaner_name), cleaner_version=_text(cleaner_version), mime_type=_text(source_version.get("response_content_type")),
                    byte_size=max(0, int(source_version.get("byte_size") or len(orig_text.encode("utf-8")))),
                    source_etag=_text(source_version.get("source_etag")), source_last_modified=_text(source_version.get("source_last_modified")),
                    http_status=source_version.get("http_status"), fetched_at=source_version.get("fetched_at") or now,
                    status=st_val, lifecycle_status=st_val, is_current=_pg_bool(True), legacy_source_id=source_id,
                    legacy_source_version_id=_text(source_version.get("id")), legacy_document_id=target_id,
                )
                _insert_dict(conn, "ai_document_revision", revision)
                decision, replayed = "new_version", False
            source_link = _record_document_source_link(conn, tenant_id=tid, document=target, version=revision, source=resolved_source, source_version=source_version, user=user)
            doc_md = _json_load(target.get("metadata_json"), {})
            doc_md = {**(doc_md if isinstance(doc_md, dict) else {}), **merged_md}
            fields: dict[str, Any] = {
                "normalized_content": norm_text, "original_content": orig_text, "content_hash": nhash or shash, "source_content_hash": shash,
                "source_fetched_at": source_version.get("fetched_at") or now, "source_etag": _text(source_version.get("source_etag")),
                "source_last_modified": _text(source_version.get("source_last_modified")), "source_http_status": source_version.get("http_status"),
                "source_byte_size": max(0, int(source_version.get("byte_size") or len(orig_text.encode("utf-8")))),
                "source_parser_name": _text(source_version.get("parser_name")), "source_parser_version": _text(source_version.get("parser_version")),
                "metadata_json": _db_json(doc_md), "ingestion_status": "ready" if norm_text else "source_only", "current_version_id": rev_id, "updated_at": now,
            }
            if is_src_id:
                fields.update(status=_text(target.get("status")) or "active", lifecycle_status="draft", lifecycle_revision=int(target.get("lifecycle_revision") or 0) + 1, lifecycle_changed_at=now, lifecycle_changed_by=_actor(user), lifecycle_reason="awaiting_publication")
            _update_doc_filtered(conn, fields, tid, target_id)
            conn.commit()
            doc = _row_dict(conn.execute("SELECT * FROM ai_document WHERE tenant_id = ? AND id = ?", (tid, target_id)).fetchone()) or target
            dv = {**_decode_revision(revision, resolved_source), "document_kind": dk}
            return {"decision": decision, "replayed": replayed, "merged": False, "changed": not replayed, "document": _decode_document_row(doc), "document_version": dv, "source_observation": _decode_observation(source_link) if source_link else None}
        except SourceRegistryError:
            conn.rollback()
            raise

def record_document_version(source: dict[str, Any], source_version: dict[str, Any], user: dict[str, Any], *, metadata: dict[str, Any] | None = None, original_content: str | bytes | None = None, normalized_content: str | None = None, collection_id: str | None = None, document_kind: str = "official_manual") -> dict[str, Any]:
    del collection_id
    return record_document_revision(_text(source.get("source_document_id") or source.get("id")), source, source_version, user, metadata=metadata, original_content=original_content, normalized_content=normalized_content, document_kind=document_kind)

def record_source_refresh_observation(source_id: str, payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    source = get_source(source_id, user)
    tid, sdoc_id = _text(source.get("tenant_id")), _text(source.get("source_document_id"))
    _authorize(user, "create", tid)
    now = _text(payload.get("checked_at")) or datetime.now(timezone.utc).isoformat()
    with _db() as conn:
        obs = _build_revision_row(
            id_value="v1obs-" + uuid.uuid4().hex, tenant_id=tid, document_id=sdoc_id, revision_no=_next_revision_no(conn, tid, sdoc_id),
            source=source, user=user, record_type="source_observation", now=now,
            fetch_url=_text(payload.get("fetch_url")) or _text(source.get("canonical_url")), content_hash=_text(payload.get("content_hash")),
            metadata_json=_db_json(payload.get("metadata") if isinstance(payload.get("metadata"), dict) else {}),
            fetch_metadata_json=_db_json({"error": payload.get("error") if isinstance(payload.get("error"), dict) else {}, "version_signal": payload.get("version_signal") if isinstance(payload.get("version_signal"), dict) else {}}),
            mime_type=_text(payload.get("response_content_type")), byte_size=max(0, int(payload.get("byte_size") or 0)),
            source_etag=_text(payload.get("source_etag")), source_last_modified=_text(payload.get("source_last_modified")),
            http_status=payload.get("http_status"), legacy_source_version_id=_text(payload.get("source_version_id")),
            observation_outcome=_text(payload.get("outcome")) or "failed", detection_type=_text(payload.get("detection_type")) or "none",
            error_code=_text(payload.get("error_code")), replacement_url=_text(payload.get("replacement_url")),
            request_method=_text(payload.get("request_method")) or "GET", checked_at=now,
        )
        _insert_dict(conn, "ai_document_revision", obs)
        conn.commit()
        return _decode_observation(obs)

def _decode_observation(row: dict[str, Any]) -> dict[str, Any]:
    fetch, md = _json_load(row.get("fetch_metadata_json"), {}), _json_load(row.get("metadata_json"), {})
    fetch, md = (fetch if isinstance(fetch, dict) else {}), (md if isinstance(md, dict) else {})
    return {
        "id": _text(row.get("id")), "tenant_id": _text(row.get("tenant_id")), "source_registry_id": _text(row.get("legacy_source_id")),
        "source_version_id": _text(row.get("legacy_source_version_id")), "checked_at": row.get("checked_at") or row.get("fetched_at"),
        "request_method": _text(row.get("request_method")) or "GET", "http_status": row.get("http_status"),
        "outcome": _text(row.get("observation_outcome")), "content_hash": _text(row.get("content_hash")),
        "byte_size": int(row.get("byte_size") or 0), "source_etag": _text(row.get("source_etag")),
        "source_last_modified": _text(row.get("source_last_modified")), "fetch_url": _text(row.get("fetch_url")),
        "response_content_type": _text(row.get("mime_type")), "error_code": _text(row.get("error_code")),
        "error": fetch.get("error") if isinstance(fetch.get("error"), dict) else {}, "metadata": md,
        "observation_count": int(md.get("observation_count") or 1), "detection_type": _text(row.get("detection_type")) or "none",
        "replacement_url": _text(row.get("replacement_url")),
        "version_signal": fetch.get("version_signal") if isinstance(fetch.get("version_signal"), dict) else {},
        "created_at": row.get("created_at"),
    }

def record_site_alert(source_id: str, payload: dict[str, Any], user: dict[str, Any]) -> dict[str, Any]:
    source = get_source(source_id, user)
    tid, doc_id = _text(source.get("tenant_id")), _text(source.get("source_document_id") or source.get("id"))
    _authorize(user, "create", tid)
    alert = copy.deepcopy(payload) if isinstance(payload, dict) else {}
    alert.update({
        "host": _text(alert.get("host"))[:255].lower(), "alert_code": _text(alert.get("alert_code"))[:128],
        "severity": _text(alert.get("severity") or "warning")[:16], "title": _text(alert.get("title") or "Official source site anomaly")[:256],
        "status": _text(alert.get("status") or "open")[:16], "source_ids": sorted({_text(i)[:128] for i in (alert.get("source_ids") or []) if _text(i)}),
    })
    if not alert["host"] or not alert["alert_code"]:
        raise SourceRegistryError("SITE_ALERT_INVALID", "Site alert host and alert_code are required")
    now = _text(alert.get("last_seen_at")) or datetime.now(timezone.utc).isoformat()
    alert.setdefault("first_seen_at", now); alert.setdefault("last_seen_at", now)
    alert.setdefault("failure_count", max(1, int(alert.get("observed_count") or 1)))
    with _db() as conn:
        vals = _build_revision_row(
            id_value="v1alert-" + uuid.uuid4().hex, tenant_id=tid, document_id=doc_id, revision_no=_next_revision_no(conn, tid, doc_id),
            source=source, user=user, record_type="site_alert", now=now, metadata_json=_db_json({"site_alert": alert}),
            observation_outcome="failed", error_code=_text(alert.get("alert_code")), checked_at=now,
        )
        _insert_dict(conn, "ai_document_revision", vals)
        conn.commit()
        return {"id": vals["id"], "source_id": _text(source.get("id")), **alert}

def list_source_refresh_observations(source_id: str, user: dict[str, Any], *, limit: int = 50) -> list[dict[str, Any]]:
    source = get_source(source_id, user)
    with _db() as conn:
        rows = conn.execute("SELECT * FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type = 'source_observation' ORDER BY checked_at DESC, id DESC LIMIT ?", (_text(source.get("tenant_id")), _text(source.get("source_document_id")), max(1, min(200, int(limit))))).fetchall()
        return [_decode_observation(_row_dict(r) or {}) for r in rows]

def get_source_refresh_status(source_id: str, user: dict[str, Any]) -> dict[str, Any]:
    source = get_source(source_id, user)
    obs, versions = list_source_refresh_observations(source_id, user, limit=200), list_source_versions(source_id, user)
    latest, lv = (obs[0] if obs else {}), (versions[0] if versions else None)
    counts = {k: 0 for k in ("not_modified", "unchanged", "changed", "failed", "removed", "replacement", "version_updated")}
    for it in obs:
        for k in (str(it.get("outcome") or ""), str(it.get("detection_type") or "none")):
            if k in counts:
                counts[k] += 1
    freshness = "never_checked" if not obs else "failed" if str(latest.get("outcome") or "") == "failed" else "attention" if str(latest.get("detection_type") or "none") in {"removed", "replacement"} else "healthy"
    return {
        "source_id": _text(source.get("id")), "tenant_id": _text(source.get("tenant_id")), "registry_status": _text(source.get("status")),
        "validation_status": _text(source.get("validation_status")) or "unvalidated", "fetch_enabled": bool(source.get("fetch_enabled")),
        "freshness_status": freshness, "last_checked_at": latest.get("checked_at"), "last_outcome": latest.get("outcome"),
        "last_detection_type": latest.get("detection_type") or "none", "last_error_code": _text(latest.get("error_code"))[:128],
        "last_content_hash": _text(latest.get("content_hash"))[:64], "last_source_version_id": _text(latest.get("source_version_id")),
        "last_http_status": latest.get("http_status"), "observation_count": len(obs), "counts": counts,
        "latest_version": {"id": _text(lv.get("id")), "content_hash": _text(lv.get("content_hash")), "byte_size": int(lv.get("byte_size") or 0), "fetched_at": lv.get("fetched_at"), "status": lv.get("status")} if lv else None,
    }

def _is_material_replacement(source: dict[str, Any], final_url: str) -> bool:
    try:
        op, rp = urlsplit(_canonicalize_url(source.get("canonical_url"))[0]), urlsplit(_canonicalize_url(final_url)[0])
    except SourceRegistryError:
        return True
    if op.hostname != rp.hostname:
        return True
    opath, rpath = op.path.rstrip("/") or "/", rp.path.rstrip("/") or "/"
    return opath != rpath and rpath not in {opath + "/index.html", opath + "/index.htm"}

def _apply_change_detection(source_id: str, user: dict[str, Any], *, detection_type: str, observation: dict[str, Any], reason_code: str, replacement_url: str = "", source_version_id: str = "") -> dict[str, Any]:
    from services.official_source_change_service import apply_official_source_detection
    try:
        return apply_official_source_detection(source_id, user, detection_type=detection_type, reason_code=reason_code, replacement_url=replacement_url, source_version_id=source_version_id, refresh_observation_id=str(observation.get("id") or ""))
    except SourceRegistryError as exc:
        return {"source_id": source_id, "applied": False, "detection_type": detection_type, "action_id": "v1change-" + str(observation.get("id") or ""), "action_status": "failed", "error_code": str(exc.code or "SOURCE_CHANGE_APPLY_FAILED")[:128], "documents_quarantined": 0, "document_errors": []}

def collect_source(source_id: str, request: dict[str, Any] | None, user: dict[str, Any], *, transport: Any = None, resolver: Any = None, client_factory: Callable[..., Any] | None = None, operational_policy: Any = None, backoff_base_seconds: float = 0.0, sleeper: Callable[[float], None] | None = None, content_sink: Callable[[bytes, str], None] | None = None) -> dict[str, Any]:
    from services.safe_outbound_http import OutboundCollectionError, check_robots_policy, safe_fetch
    source = get_source(source_id, user)
    method = _text((request or {}).get("method") or "GET").upper()
    latest = (list_source_versions(source_id, user) or [None])[0]
    policy = source.get("collection_policy") if isinstance(source.get("collection_policy"), dict) else copy.deepcopy(_DEFAULT_COLLECTION_POLICY)
    src_fetch = {**source, "collection_policy": policy}
    robots = check_robots_policy(src_fetch, transport=transport, resolver=resolver, client_factory=client_factory, backoff_base_seconds=backoff_base_seconds, sleeper=sleeper or time.sleep) if operational_policy else {"policy": "not_checked", "outcome": "not_checked", "allowed": True, "error_code": "", "status_code": None, "bytes_read": 0, "review_required": False}
    if not robots.get("allowed"):
        code = _text(robots.get("error_code")) or "ROBOTS_POLICY_DENIED"
        record_source_refresh_observation(source_id, {"request_method": method, "outcome": "failed", "error_code": code, "error": {"code": code}, "metadata": {"robots": robots}}, user)
        raise SourceRegistryError(code, "Source collection was denied by the registered robots policy", status_code=403, details={"robots_outcome": _text(robots.get("outcome"))})
    _audit(event_type="fetch_started", user=user, source=source, details={"method": method, "robots_outcome": _text(robots.get("outcome"))})
    try:
        result = safe_fetch(src_fetch, method=method, transport=transport, resolver=resolver, client_factory=client_factory, conditional_headers={"if-none-match": (latest or {}).get("source_etag") or "", "if-modified-since": (latest or {}).get("source_last_modified") or ""}, backoff_base_seconds=backoff_base_seconds, sleeper=sleeper or time.sleep)
    except OutboundCollectionError as exc:
        details = dict(exc.details or {}) if isinstance(exc.details, dict) else {}
        sc = int(details.get("http_status") or 0)
        det = "removed" if exc.code == "OUTBOUND_HTTP_SOURCE_NOT_FOUND" and sc in {404, 410} and latest else "none"
        ecode = "OFFICIAL_SOURCE_REMOVED" if det == "removed" else exc.code
        obs = record_source_refresh_observation(source_id, {"request_method": method, "http_status": sc or None, "outcome": "failed", "source_version_id": (latest or {}).get("id") or "", "content_hash": (latest or {}).get("content_hash") or "", "byte_size": (latest or {}).get("byte_size") or 0, "error_code": ecode, "error": {"code": ecode}, "detection_type": det, "version_signal": {"previous_content_hash": (latest or {}).get("content_hash") or "", "http_status": sc}}, user)
        if det == "removed":
            app = _apply_change_detection(source_id, user, detection_type="removed", observation=obs, reason_code=f"HTTP_{sc}", source_version_id=str((latest or {}).get("id") or ""))
            return {"source_id": source_id, "fetch": {"status_code": sc, "not_modified": False, "bytes_read": 0}, "version": None, "policy": {"robots": robots}, "refresh": {"outcome": "changed", "collection_outcome": "failed", "error_code": "OFFICIAL_SOURCE_REMOVED", "content_hash": (latest or {}).get("content_hash") or "", "source_version_id": (latest or {}).get("id") or "", "observation_id": obs.get("id"), "detection_type": "removed", "change_application": app}}
        raise SourceRegistryError(exc.code, exc.message, status_code=exc.status_code, details=exc.details) from exc
    fmd = result.as_dict(include_content=False)
    _audit(event_type="fetch_completed", user=user, source=source, details={"method": method, "status_code": result.status_code, "not_modified": bool(result.not_modified), "bytes_read": int(result.bytes_read or 0)})
    if result.not_modified:
        obs = record_source_refresh_observation(source_id, {"request_method": method, "http_status": result.status_code, "outcome": "not_modified", "source_version_id": (latest or {}).get("id") or "", "content_hash": (latest or {}).get("content_hash") or "", "byte_size": (latest or {}).get("byte_size") or 0, "source_etag": result.source_etag or (latest or {}).get("source_etag") or "", "source_last_modified": result.source_last_modified or (latest or {}).get("source_last_modified") or "", "fetch_url": result.final_url, "response_content_type": result.content_type, "metadata": {"conditional_request": True}, "detection_type": "none", "version_signal": {"previous_content_hash": (latest or {}).get("content_hash") or "", "http_status": result.status_code}}, user)
        return {"source_id": source_id, "fetch": fmd, "version": None, "policy": {"robots": robots}, "refresh": {"outcome": "not_modified", "content_hash": (latest or {}).get("content_hash") or "", "source_version_id": (latest or {}).get("id") or "", "observation_id": obs.get("id"), "detection_type": "none", "change_application": None}}
    if method == "HEAD":
        return {"source_id": source_id, "fetch": fmd, "version": None, "policy": {"robots": robots}}
    if content_sink is not None:
        content_sink(result.content, result.content_type)
    version = record_source_version(source_id, {"content": result.content, "fetched_at": _now(), "parser_name": policy.get("parser_name"), "parser_version": policy.get("parser_version"), "source_etag": result.source_etag, "source_last_modified": result.source_last_modified, "fetch_url": result.final_url, "response_content_type": result.content_type, "http_status": result.status_code, "verification_method": "v1_safe_outbound_http", "metadata": {"redirect_chain": list(result.redirect_chain), "resolved_addresses": list(result.resolved_addresses), "bytes_read": result.bytes_read, "elapsed_ms": result.elapsed_ms}, "status": "fetched"}, user)
    outcome = "unchanged" if version.get("deduplicated") else "changed"
    det = "replacement" if _is_material_replacement(source, result.final_url) else ("version_updated" if latest and outcome == "changed" and _text(source.get("source_kind")) in _OFFICIAL_KINDS else "none")
    obs = record_source_refresh_observation(source_id, {"request_method": method, "http_status": result.status_code, "outcome": outcome, "source_version_id": version.get("id") or "", "content_hash": version.get("content_hash") or "", "byte_size": version.get("byte_size") or result.bytes_read, "source_etag": result.source_etag, "source_last_modified": result.source_last_modified, "fetch_url": result.final_url, "response_content_type": result.content_type, "metadata": {"conditional_request": bool(latest), "deduplicated": bool(version.get("deduplicated"))}, "detection_type": det, "replacement_url": result.final_url if det == "replacement" else "", "version_signal": {"previous_content_hash": (latest or {}).get("content_hash") or "", "new_content_hash": version.get("content_hash") or "", "redirected": bool(result.redirect_chain)}}, user)
    app = _apply_change_detection(source_id, user, detection_type=det, observation=obs, reason_code="OFFICIAL_SOURCE_REPLACED", replacement_url=result.final_url, source_version_id=str(version.get("id") or "")) if det == "replacement" else None
    version["refresh_observation_id"], version["detection_type"] = obs.get("id"), det
    return {"source_id": source_id, "fetch": fmd, "version": version, "policy": {"robots": robots}, "refresh": {"outcome": outcome, "content_hash": version.get("content_hash") or "", "source_version_id": version.get("id") or "", "observation_id": obs.get("id"), "detection_type": det, "replacement_url": result.final_url if det == "replacement" else "", "change_application": app}}

__all__ = [
    "SourceRegistryError", "REGISTRY_STATUSES", "VERSION_STATUSES", "SOURCE_TYPES", "SOURCE_KINDS", "TRUST_LEVELS",
    "validate_official_url_input", "create_source", "list_sources", "get_source", "update_source", "validate_source",
    "enable_source", "disable_source", "quarantine_source_for_change", "delete_source", "record_source_version",
    "list_source_versions", "record_source_refresh_observation", "list_source_refresh_observations", "get_source_refresh_status",
    "record_document_revision", "record_document_version", "record_site_alert", "collect_source", "_canonicalize_url", "_decode_registry",
]
