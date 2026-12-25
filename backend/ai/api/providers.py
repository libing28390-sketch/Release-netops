"""FastAPI Router for AI Providers Management & Connection Testing."""
from __future__ import annotations
import json, logging, math, re, uuid
from datetime import datetime, timedelta, timezone
from fnmatch import fnmatchcase
from urllib.parse import urlparse
from fastapi import APIRouter, Depends, HTTPException, Query, status
from database.core import get_db_connection
from ai.security.crypto import encrypt_api_key, mask_api_key, require_configured_master_key
from ai.security.permissions import require_ai_permission
from ai.security.gateway import deployment_endpoint_allowed, endpoint_host
from ai.security.provider_proxy import (
    ProviderProxySecurityError, ProviderProxyStorageError, assert_provider_proxy_allowed,
    resolve_provider_proxy_url, safe_provider_proxy_summary, store_provider_proxy_url,
)
from ai.schemas.provider import AIProviderCreate, AIProviderPageResponse, AIProviderResponse, AIProviderTestResponse, AIProviderUpdate, SUPPORTED_PROVIDER_TYPES
from api.knowledge_contracts import ProviderKeyInvalidationRequest, ProviderKeyRotationRequest
from ai.gateway.exceptions import AIException
from ai.gateway.llm_gateway import llm_gateway
from ai.gateway.limits import ai_limits
from core.config import settings
from services.audit_service import log_audit_event

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/providers", tags=["AI Providers"])
ALLOWLIST_EXCEEDS_DEPLOYMENT_CODE = "AI_PROVIDER_ALLOWLIST_EXCEEDS_DEPLOYMENT"
_FNMATCH_SPECIALS = ("*", "?", "[")
_DEEPSEEK_URLS = {"https://api.deepseek.com", "https://api.deepseek.com/v1"}
_AUDITED_FIELDS = (
    "name", "provider_type", "base_url", "timeout", "max_retries", "enabled",
    "data_region", "allowed_data_classification", "no_training_confirmed",
    "retention_days", "data_processing_agreement_ref", "agreement_reviewed_at",
)
_HIGH_SEVERITY_FIELDS = {"base_url", "provider_type", "key_configured", "key_version", "allowed_data_classification", "data_region", "approved_endpoint_patterns"}
_PROVIDER_SELECT = (
    "SELECT id, name, provider_type, base_url, api_key_masked, timeout, max_retries, proxy_url, enabled, "
    "created_by, created_at, updated_at, tags_json, health_status, last_health_check_at, last_success_at, "
    "last_error_code, data_region, allowed_data_classification, no_training_confirmed, retention_days, "
    "data_processing_agreement_ref, agreement_reviewed_at, approved_endpoint_patterns_json FROM ai_provider"
)

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def _decode_str_list(raw, *, strip_slash: bool = False) -> list[str]:
    if isinstance(raw, (list, tuple)):
        items = list(raw)
    elif raw:
        try:
            parsed = json.loads(str(raw))
        except (TypeError, ValueError, json.JSONDecodeError):
            parsed = []
        items = parsed if isinstance(parsed, list) else []
    else:
        items = []
    out = []
    for item in items:
        if isinstance(item, str):
            val = item.strip().rstrip("/") if strip_slash else item.strip()
            if val:
                out.append(val)
    return out

def _proxy_summary(proxy_url: str | None) -> str | None:
    if not proxy_url:
        return None
    try:
        return safe_provider_proxy_summary(str(proxy_url))
    except ProviderProxySecurityError:
        return "(set)"

def _provider_snapshot(conn, provider_id: str) -> dict | None:
    row = conn.execute(
        f"SELECT {', '.join(_AUDITED_FIELDS)}, proxy_url, api_key_masked, approved_endpoint_patterns_json, tags_json FROM ai_provider WHERE id = ?",
        (provider_id,),
    ).fetchone()
    if not row:
        return None
    snap = {f: row[i] for i, f in enumerate(_AUDITED_FIELDS)}
    snap["enabled"], snap["no_training_confirmed"] = bool(snap["enabled"]), bool(snap["no_training_confirmed"])
    snap["proxy"], snap["key_configured"] = _proxy_summary(row[12]), bool(row[13])
    snap["approved_endpoint_patterns"] = row[14] if isinstance(row[14], list) else str(row[14] or "[]")[:1000]
    snap["tags"] = row[15] if isinstance(row[15], (list, dict)) else str(row[15] or "[]")[:500]
    return snap

def _audit_provider(user, *, event_type: str, provider_id: str, summary: str, severity: str = "medium",
                    before: dict | None = None, after: dict | None = None, details: dict | None = None, conn=None) -> None:
    savepoint = f"ai_provider_audit_{uuid.uuid4().hex[:8]}"
    if conn is not None:
        conn.execute(f"SAVEPOINT {savepoint}")
    try:
        log_audit_event(
            event_type=event_type, category="ai_provider", severity=severity, status="success", summary=summary,
            actor_id=str(user.get("user_id") or user.get("id") or "") or None,
            actor_username=str(user.get("username") or "") or None, actor_role=str(user.get("role") or "") or None,
            target_type="ai_provider", target_id=provider_id, target_name=str((after or before or {}).get("name") or "") or None,
            before=before, after=after, details=details, conn=conn,
        )
    except Exception:
        if conn is not None:
            try:
                conn.execute(f"ROLLBACK TO SAVEPOINT {savepoint}")
            except Exception:
                logger.debug("AI provider audit savepoint rollback failed code=AI_AUDIT_SAVEPOINT_FAILED")
        logger.warning("AI provider audit write failed event=%s code=AI_AUDIT_WRITE_FAILED", event_type)
        return
    if conn is not None:
        conn.execute(f"RELEASE SAVEPOINT {savepoint}")

def _changed_fields(before: dict | None, after: dict | None) -> list[str]:
    b, a = before or {}, after or {}
    return sorted(k for k in set(b) | set(a) if b.get(k) != a.get(k))

def _history_retention_days() -> int:
    try:
        return max(1, int(getattr(settings, "AI_PROVIDER_KEY_HISTORY_RETENTION_DAYS", 30) or 30))
    except (TypeError, ValueError):
        return 30

def _purge_key_history(conn, provider_id: str | None = None) -> int:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=_history_retention_days())).isoformat()
    scope_sql, scope_params = (" AND provider_id = ?", [provider_id]) if provider_id else ("", [])
    cur = conn.execute(
        "UPDATE ai_provider_key_rotation SET api_key_encrypted = NULL WHERE api_key_encrypted IS NOT NULL AND "
        "(status = 'invalidated' OR (status = 'retired' AND COALESCE(retired_at, created_at) < ?))" + scope_sql,
        (cutoff, *scope_params),
    )
    return int(getattr(cur, "rowcount", 0) or 0)

def _store_new_key(conn, provider_id: str, api_key: str, *, actor: str, reason: str, now_iso: str) -> tuple[str, str, int]:
    encrypted, masked = encrypt_api_key(api_key, provider_id=provider_id), mask_api_key(api_key)
    version = int((conn.execute("SELECT COALESCE(MAX(key_version), 0) FROM ai_provider_key_rotation WHERE provider_id = ?", (provider_id,)).fetchone() or [0])[0]) + 1
    conn.execute("UPDATE ai_provider_key_rotation SET status = 'retired', retired_at = ? WHERE provider_id = ? AND status = 'active'", (now_iso, provider_id))
    conn.execute(
        "INSERT INTO ai_provider_key_rotation (id, provider_id, key_version, status, api_key_encrypted, api_key_masked, created_by, created_at) VALUES (?, ?, ?, 'active', ?, ?, ?, ?)",
        (f"key_{uuid.uuid4().hex[:12]}", provider_id, version, encrypted, masked, actor, now_iso),
    )
    conn.execute(
        "INSERT INTO ai_provider_key_audit (id, provider_id, key_version, action, actor_id, reason_code, created_at) VALUES (?, ?, ?, 'rotate', ?, ?, ?)",
        (f"keyaudit_{uuid.uuid4().hex[:12]}", provider_id, version, actor, reason[:80], now_iso),
    )
    _purge_key_history(conn, provider_id)
    return encrypted, masked, version

def _record_key_invalidation(conn, provider_id: str, actor: str, reason: str, now_iso: str, *, key_version: int | None = None, revoke_rotation: bool = True) -> None:
    if revoke_rotation:
        conn.execute("UPDATE ai_provider_key_rotation SET status = 'invalidated', invalidated_at = ?, api_key_encrypted = NULL WHERE provider_id = ? AND status = 'active'", (now_iso, provider_id))
    conn.execute(
        "INSERT INTO ai_provider_key_audit (id, provider_id, key_version, action, actor_id, reason_code, created_at) VALUES (?, ?, ?, 'invalidate', ?, ?, ?)",
        (f"keyaudit_{uuid.uuid4().hex[:12]}", provider_id, key_version, actor, reason, now_iso),
    )

def _require_key_storage() -> None:
    try:
        require_configured_master_key()
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail="Provider key storage is unavailable until the master key is configured") from exc

def _normalize_provider_type(value) -> str:
    return str(value or "").strip().lower().replace("-", "_")

def _is_local_loopback_http_endpoint(provider_type: str | None, base_url: str | None) -> bool:
    if _normalize_provider_type(provider_type) not in {"ollama", "local"} or not base_url:
        return False
    try:
        parsed = urlparse(str(base_url).strip())
        return parsed.scheme.lower() == "http" and (parsed.hostname or "").lower() in {"127.0.0.1", "localhost", "::1"}
    except ValueError:
        return False

def _validate_provider_endpoint(provider_type: str, base_url: str | None) -> None:
    if not base_url:
        raise HTTPException(status_code=400, detail="base_url is required so the provider endpoint can be checked against egress policy")
    if urlparse(base_url.rstrip("/")).scheme == "https" or _is_local_loopback_http_endpoint(provider_type, base_url):
        return
    raise HTTPException(status_code=400, detail="Provider base_url must use HTTPS; HTTP is allowed only for local Ollama endpoints")

def _validate_deployment_endpoint(provider_type: str | None, base_url: str | None) -> None:
    if base_url and not _is_local_loopback_http_endpoint(provider_type, base_url) and not deployment_endpoint_allowed(base_url):
        raise HTTPException(status_code=400, detail="Provider endpoint host is not in the deployment allowlist (AI_PROVIDER_ENDPOINT_ALLOWLIST)")

def _validate_deployment_proxy(proxy_url: str | None) -> None:
    try:
        assert_provider_proxy_allowed(proxy_url)
    except ProviderProxySecurityError:
        raise HTTPException(status_code=400, detail="Provider proxy requires a host in the deployment allowlist (AI_PROVIDER_ENDPOINT_ALLOWLIST)") from None

def _validate_provider_egress(provider_type: str, base_url: str | None, proxy_url: str | None) -> None:
    _validate_deployment_proxy(proxy_url)
    _validate_provider_endpoint(provider_type, base_url)
    _validate_deployment_endpoint(provider_type, base_url)
    if provider_type == "deepseek" and base_url and base_url.rstrip("/") not in _DEEPSEEK_URLS:
        raise HTTPException(status_code=400, detail="DeepSeek provider must use the official HTTPS endpoint")

def _store_proxy_config(proxy_url: str | None, provider_id: str) -> tuple[str | None, str | None]:
    try:
        return store_provider_proxy_url(proxy_url, provider_id)
    except ProviderProxySecurityError:
        raise HTTPException(status_code=400, detail="Provider proxy URL is invalid") from None
    except ProviderProxyStorageError:
        raise HTTPException(status_code=503, detail="Provider proxy encryption is unavailable") from None

def _deployment_host_patterns() -> list[str]:
    raw = str(getattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "") or "")
    out = []
    for item in raw.split(","):
        item = item.strip().lower()
        if item:
            host = endpoint_host(item) if "://" in item else item
            if host:
                out.append(host)
    return out

def _pattern_host(pattern: str) -> str | None:
    _, sep, rest = str(pattern).partition("://")
    if not sep:
        return None
    netloc = re.split(r"[/#]", rest, maxsplit=1)[0]
    if not netloc or "@" in netloc or "\\" in netloc:
        return None
    if netloc.startswith("["):
        end = netloc.find("]")
        return netloc[1:end].lower() if end > 1 else None
    return netloc.rsplit(":", 1)[0].lower() if ":" in netloc else netloc.lower()

def _pattern_within_deployment(pattern: str, base_url: str, deployment: list[str]) -> bool:
    if not deployment:
        return pattern == base_url.rstrip("/")
    host = _pattern_host(pattern)
    if not host:
        return False
    has_wild = any(ch in host for ch in _FNMATCH_SPECIALS)
    return any(host == allowed or (not has_wild and fnmatchcase(host, allowed)) for allowed in deployment)

def _require_within_deployment_allowlist(base_url: str, patterns: list[str]) -> None:
    deployment = _deployment_host_patterns()
    rejected = [p for p in patterns if not _pattern_within_deployment(p, base_url, deployment)]
    if not rejected:
        return
    msg = (
        f"外发白名单超出了部署级白名单的范围：{'、'.join(rejected[:5])}。这里只能在部署级白名单范围内收窄；如需放行新的地址，请先由服务器管理员在服务器配置 AI_PROVIDER_ENDPOINT_ALLOWLIST 中添加。"
        if deployment else "服务器未启用额外的部署级白名单，Provider 外发白名单请填写当前 Base URL，或留空以自动填充。"
    )
    raise HTTPException(status_code=400, detail={"code": ALLOWLIST_EXCEEDS_DEPLOYMENT_CODE, "message": msg, "details": {"rejected_patterns": rejected[:32], "deployment_allowlist_configured": bool(deployment)}})

def _validate_endpoint_allowlist(provider_type: str, base_url: str | None, patterns: list[str] | None) -> list[str]:
    normalized = [str(i).strip().rstrip("/") for i in (patterns or []) if str(i).strip()]
    if not base_url or _is_local_loopback_http_endpoint(provider_type, base_url):
        return normalized
    base_clean = str(base_url).rstrip("/")
    if not normalized:
        normalized = [base_clean]
    parsed_base = urlparse(base_clean)
    if parsed_base.scheme != "https" or not parsed_base.hostname:
        raise HTTPException(status_code=400, detail="Cloud provider endpoint allowlist requires an HTTPS URL")
    for p in normalized:
        pp = urlparse(p.replace("*", "allowlist-wildcard"))
        if pp.scheme != "https" or not pp.hostname:
            raise HTTPException(status_code=400, detail="approved_endpoint_patterns must contain HTTPS URL patterns")
    _require_within_deployment_allowlist(str(base_url), normalized)
    if not any(fnmatchcase(base_clean, p) for p in normalized):
        raise HTTPException(status_code=400, detail="base_url is not covered by approved_endpoint_patterns")
    return normalized

def _row_to_provider(row) -> AIProviderResponse:
    return AIProviderResponse(
        id=row[0], name=row[1], provider_type=row[2], base_url=row[3], api_key_masked=row[4],
        timeout=row[5], max_retries=row[6], proxy_url=_proxy_summary(row[7]), enabled=bool(row[8]), created_by=row[9],
        created_at=row[10], updated_at=row[11], health_status=row[13] or "unknown", last_health_check_at=row[14],
        last_success_at=row[15], last_error_code=row[16], tags=_decode_str_list(row[12] if len(row) > 12 else None),
        data_region=row[17] or "unknown", allowed_data_classification=row[18] or "PUBLIC",
        no_training_confirmed=bool(row[19]) if len(row) > 19 else False,
        retention_days=(int(row[20]) if len(row) > 20 and row[20] is not None else None),
        data_processing_agreement_ref=(row[21] if len(row) > 21 else None),
        agreement_reviewed_at=(row[22] if len(row) > 22 else None),
        approved_endpoint_patterns=_decode_str_list(row[23] if len(row) > 23 else None),
    )

def _provider_filter_sql(search: str, data_region: str, health_status: str, enabled: bool | None, provider_type: str, tag: str) -> tuple[str, list[object]]:
    clauses, params = [], []
    if search.strip():
        needle = f"%{search.strip().lower()}%"
        clauses.append("(LOWER(name) LIKE ? OR LOWER(provider_type) LIKE ? OR LOWER(COALESCE(base_url, '')) LIKE ? OR LOWER(COALESCE(data_region, '')) LIKE ? OR LOWER(COALESCE(health_status, '')) LIKE ? OR LOWER(COALESCE(tags_json, '')) LIKE ?)")
        params.extend([needle] * 6)
    for col, val in (("LOWER(COALESCE(data_region, 'unknown')) = ?", data_region), ("LOWER(COALESCE(health_status, 'unknown')) = ?", health_status), ("LOWER(provider_type) = ?", provider_type)):
        if val.strip():
            clauses.append(col)
            params.append(val.strip().lower())
    if enabled is not None:
        clauses.append("enabled = ?")
        params.append(int(enabled))
    if tag.strip():
        clauses.append("LOWER(COALESCE(tags_json, '')) LIKE ?")
        params.append(f"%{json.dumps(tag.strip().lower())}%")
    return (f"WHERE {' AND '.join(clauses)}" if clauses else ""), params

def _provider_page_facets(cursor) -> dict[str, list[str]]:
    regions, statuses, types, tags = set(), set(), set(), set()
    for region, st, ptype, raw_tags in cursor.execute("SELECT COALESCE(data_region, 'unknown'), COALESCE(health_status, 'unknown'), provider_type, tags_json FROM ai_provider").fetchall():
        if region is not None: regions.add(str(region))
        if st is not None: statuses.add(str(st))
        if ptype is not None: types.add(str(ptype))
        if raw_tags is not None: tags.update(_decode_str_list(raw_tags))
    return {"data_regions": sorted(regions), "health_statuses": sorted(statuses), "provider_types": sorted(types), "tags": sorted(tags, key=str.casefold)}

@router.get("")
def list_providers(
    search: str = Query(default="", max_length=256), data_region: str = Query(default="", max_length=64),
    health_status: str = Query(default="", max_length=32), enabled: bool | None = Query(default=None),
    provider_type: str = Query(default="", max_length=64), tag: str = Query(default="", max_length=64),
    page: int | None = Query(default=None, ge=1), page_size: int = Query(default=20, ge=1, le=100),
    user=Depends(require_ai_permission("ai.provider.manage")),
):
    del user
    with get_db_connection() as conn:
        cur = conn.cursor()
        where_sql, params = _provider_filter_sql(search, data_region, health_status, enabled, provider_type, tag)
        is_paged = page is not None or bool(search.strip() or data_region.strip() or health_status.strip() or provider_type.strip() or tag.strip() or enabled is not None)
        if not is_paged:
            try:
                rows = cur.execute(_PROVIDER_SELECT + " ORDER BY created_at DESC, id DESC").fetchall()
            except Exception:
                rows = cur.execute("SELECT id, name, provider_type, base_url, api_key_masked, timeout, max_retries, proxy_url, enabled, created_by, created_at, updated_at, NULL, 'unknown', NULL, NULL, NULL, 'unknown', 'PUBLIC', 0, NULL, NULL, NULL, '[]' FROM ai_provider ORDER BY created_at DESC, id DESC").fetchall()
            return [_row_to_provider(r) for r in rows]
        total = int((cur.execute(f"SELECT COUNT(*) FROM ai_provider {where_sql}", tuple(params)).fetchone() or [0])[0])
        total_pages = max(1, math.ceil(total / page_size))
        eff_page = min(page or 1, total_pages)
        rows = cur.execute(_PROVIDER_SELECT + f" {where_sql} ORDER BY created_at DESC, id DESC LIMIT ? OFFSET ?", tuple([*params, page_size, (eff_page - 1) * page_size])).fetchall()
        return AIProviderPageResponse(items=[_row_to_provider(r) for r in rows], total=total, page=eff_page, page_size=page_size, total_pages=total_pages, facets=_provider_page_facets(cur))

@router.post("", response_model=AIProviderResponse, status_code=status.HTTP_201_CREATED)
def create_provider(payload: AIProviderCreate, user=Depends(require_ai_permission("ai.provider.manage"))):
    _validate_provider_egress(payload.provider_type, payload.base_url, payload.proxy_url)
    approved_patterns = _validate_endpoint_allowlist(payload.provider_type, payload.base_url, payload.approved_endpoint_patterns)
    now_iso, p_id, username = _now_iso(), f"prov_{uuid.uuid4().hex[:12]}", user.get("username", "admin")
    safe_proxy, enc_proxy = _store_proxy_config(payload.proxy_url, p_id)
    if payload.api_key:
        _require_key_storage()
    masked_key = mask_api_key(payload.api_key) if payload.api_key else None
    with get_db_connection() as conn:
        cur = conn.cursor()
        if cur.execute("SELECT id FROM ai_provider WHERE name = ?", (payload.name,)).fetchone():
            raise HTTPException(status_code=409, detail="Provider name already exists")
        cur.execute(
            "INSERT INTO ai_provider (id, name, provider_type, base_url, api_key_encrypted, api_key_masked, timeout, max_retries, proxy_url, proxy_url_encrypted, enabled, created_by, created_at, updated_at, tags_json, health_status, data_region, allowed_data_classification, no_training_confirmed, retention_days, data_processing_agreement_ref, agreement_reviewed_at, approved_endpoint_patterns_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'unknown', ?, ?, ?, ?, ?, ?, ?)",
            (p_id, payload.name, payload.provider_type, payload.base_url, None, None, payload.timeout, payload.max_retries, safe_proxy, enc_proxy, int(payload.enabled), username, now_iso, now_iso, json.dumps(payload.tags, ensure_ascii=False), payload.data_region, payload.allowed_data_classification, int(payload.no_training_confirmed), payload.retention_days, payload.data_processing_agreement_ref, payload.agreement_reviewed_at, json.dumps(approved_patterns, ensure_ascii=False)),
        )
        key_version = None
        if payload.api_key:
            enc_key, masked_key, key_version = _store_new_key(conn, p_id, payload.api_key, actor=username, reason="provider_created", now_iso=now_iso)
            conn.execute("UPDATE ai_provider SET api_key_encrypted = ?, api_key_masked = ?, adapter_key_version = ? WHERE id = ?", (enc_key, masked_key, key_version, p_id))
        if payload.default_model_code:
            code, m_id = payload.default_model_code, f"model_{uuid.uuid4().hex[:12]}"
            has_default = (cur.execute("SELECT COUNT(*) FROM ai_model WHERE is_default = 1 AND enabled = 1").fetchone() or [0])[0] > 0
            label = f"{payload.name} ({code})"
            cur.execute(
                "INSERT INTO ai_model (id, provider_id, name, model_code, model_type, thinking_supported, tool_call_supported, json_supported, context_length, max_output_tokens, default_temperature, default_max_tokens, enabled, is_default, priority, created_at, updated_at, stream_supported, display_name) "
                "VALUES (?, ?, ?, ?, 'chat', 0, 1, 1, 131072, 16384, 0.7, 4096, 1, ?, 10, ?, ?, 1, ?)",
                (m_id, p_id, label, code, 0 if has_default else 1, now_iso, now_iso, label),
            )
            default_scenes = ("chat", "agent", "config_diff", "alarm_analysis", "command_explain")
            existing = {str(r[0]) for r in cur.execute(f"SELECT scene FROM ai_model_route WHERE scene IN ({','.join('?' for _ in default_scenes)})", default_scenes).fetchall()}
            missing = [(f"route_{uuid.uuid4().hex[:12]}", s, m_id, now_iso, now_iso) for s in default_scenes if s not in existing]
            if missing:
                cur.executemany("INSERT INTO ai_model_route (id, scene, model_id, enabled, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?)", missing)
        _audit_provider(user, event_type="ai_provider.created", provider_id=p_id, summary=f"AI Provider created: {payload.name}", after=_provider_snapshot(conn, p_id), details={"default_model_code": payload.default_model_code, "key_version": key_version}, conn=conn)
        conn.commit()
    return AIProviderResponse(
        id=p_id, name=payload.name, provider_type=payload.provider_type, base_url=payload.base_url, api_key_masked=masked_key,
        timeout=payload.timeout, max_retries=payload.max_retries, proxy_url=safe_proxy, enabled=payload.enabled, created_by=username,
        created_at=now_iso, updated_at=now_iso, tags=payload.tags, data_region=payload.data_region,
        allowed_data_classification=payload.allowed_data_classification, no_training_confirmed=payload.no_training_confirmed,
        retention_days=payload.retention_days, data_processing_agreement_ref=payload.data_processing_agreement_ref,
        agreement_reviewed_at=payload.agreement_reviewed_at, approved_endpoint_patterns=approved_patterns,
    )

@router.put("/{provider_id}", response_model=AIProviderResponse)
def update_provider(provider_id: str, payload: AIProviderUpdate, user=Depends(require_ai_permission("ai.provider.manage"))):
    now_iso, actor = _now_iso(), user.get("username", "admin")
    with get_db_connection() as conn:
        cur = conn.cursor()
        row = cur.execute("SELECT id, api_key_encrypted, api_key_masked, provider_type, base_url, approved_endpoint_patterns_json, proxy_url, proxy_url_encrypted FROM ai_provider WHERE id = ?", (provider_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Provider '{provider_id}' not found.")
        next_type = payload.provider_type or row[3]
        next_url = payload.base_url if payload.base_url is not None else row[4]
        cur_proxy, cur_proxy_cipher = (row[6] if len(row) > 6 else None), (row[7] if len(row) > 7 else None)
        proxy_was_set = "proxy_url" in payload.model_fields_set
        if proxy_was_set and (payload.proxy_url is None or not str(payload.proxy_url).strip()):
            next_proxy, next_proxy_cipher, resolved_proxy = None, None, None
        elif proxy_was_set and str(payload.proxy_url).strip() != str(cur_proxy or ""):
            resolved_proxy = str(payload.proxy_url)
            _validate_deployment_proxy(resolved_proxy)
            next_proxy, next_proxy_cipher = _store_proxy_config(resolved_proxy, provider_id)
        else:
            try:
                resolved_proxy = resolve_provider_proxy_url(cur_proxy, cur_proxy_cipher, provider_id)
            except ProviderProxySecurityError:
                raise HTTPException(status_code=503, detail="Stored provider proxy configuration is unavailable") from None
            next_proxy, next_proxy_cipher = cur_proxy, cur_proxy_cipher
        _validate_provider_egress(next_type, next_url, resolved_proxy)
        approved_patterns = None
        if payload.approved_endpoint_patterns is not None:
            approved_patterns = _validate_endpoint_allowlist(next_type, next_url, payload.approved_endpoint_patterns)
        elif next_url and not _is_local_loopback_http_endpoint(next_type, next_url):
            existing_patterns = _decode_str_list(row[5] if len(row) > 5 else None, strip_slash=True)
            norm_next = str(next_url).strip().rstrip("/")
            to_check = [norm_next] if (payload.base_url is not None and not any(fnmatchcase(norm_next, p) for p in existing_patterns)) else existing_patterns
            validated = _validate_endpoint_allowlist(next_type, next_url, to_check)
            if payload.base_url is not None:
                approved_patterns = validated
        if payload.name is not None and cur.execute("SELECT id FROM ai_provider WHERE name = ? AND id <> ?", (payload.name, provider_id)).fetchone():
            raise HTTPException(status_code=409, detail="Provider name already exists")
        enc_key, masked_key = row[1], row[2]
        endpoint_changed = (payload.base_url is not None and endpoint_host(next_url) != endpoint_host(row[4])) or (payload.provider_type is not None and _normalize_provider_type(next_type) != _normalize_provider_type(row[3]))
        key_cleared = endpoint_changed and not payload.api_key and bool(row[1])
        if key_cleared:
            enc_key, masked_key = None, None
        before, new_key_version = _provider_snapshot(conn, provider_id), None
        if payload.api_key:
            _require_key_storage()
            enc_key, masked_key, new_key_version = _store_new_key(conn, provider_id, payload.api_key, actor=actor, reason="endpoint_changed_key_replaced" if endpoint_changed else "provider_updated", now_iso=now_iso)
        elif payload.api_key is not None and row[1]:
            enc_key, masked_key = None, None
            _record_key_invalidation(conn, provider_id, actor, "cleared_in_edit", now_iso)
        fields, params = [], []
        key_changed = payload.api_key is not None or key_cleared
        simple_updates = (
            ("name", payload.name), ("provider_type", payload.provider_type), ("base_url", payload.base_url),
            ("timeout", payload.timeout), ("max_retries", payload.max_retries),
            ("enabled", int(payload.enabled) if payload.enabled is not None else None),
            ("tags_json", json.dumps(payload.tags, ensure_ascii=False) if payload.tags is not None else None),
            ("data_region", payload.data_region), ("allowed_data_classification", payload.allowed_data_classification),
            ("no_training_confirmed", int(payload.no_training_confirmed) if payload.no_training_confirmed is not None else None),
            ("data_processing_agreement_ref", payload.data_processing_agreement_ref),
        )
        for col, val in simple_updates:
            if val is not None:
                fields.append(f"{col} = ?"); params.append(val)
        if key_changed:
            fields.extend(["api_key_encrypted = ?", "api_key_masked = ?"]); params.extend([enc_key, masked_key])
        if new_key_version is not None:
            fields.append("adapter_key_version = ?"); params.append(new_key_version)
        if key_changed or endpoint_changed:
            fields.extend(["health_status = 'unknown'", "last_health_check_at = NULL", "last_success_at = NULL", "last_error_code = NULL", "last_error_at = NULL"])
        if proxy_was_set:
            fields.extend(["proxy_url = ?", "proxy_url_encrypted = ?"]); params.extend([next_proxy, next_proxy_cipher])
        if payload.retention_days is not None or "retention_days" in payload.model_fields_set:
            fields.append("retention_days = ?"); params.append(payload.retention_days)
        if payload.agreement_reviewed_at is not None or "agreement_reviewed_at" in payload.model_fields_set:
            fields.append("agreement_reviewed_at = ?"); params.append(payload.agreement_reviewed_at or None)
        if approved_patterns is not None:
            fields.append("approved_endpoint_patterns_json = ?"); params.append(json.dumps(approved_patterns or [], ensure_ascii=False))
        fields.append("updated_at = ?"); params.extend([now_iso, provider_id])
        cur.execute(f"UPDATE ai_provider SET {', '.join(fields)} WHERE id = ?", tuple(params))
        if endpoint_changed and row[1]:
            _record_key_invalidation(conn, provider_id, actor, "endpoint_changed" if key_cleared else "endpoint_changed_key_replaced", now_iso, revoke_rotation=key_cleared)
        after = _provider_snapshot(conn, provider_id)
        changed = _changed_fields(before, after)
        if new_key_version is not None and "key_configured" not in changed:
            changed = sorted([*changed, "key_version"])
        if changed:
            toggled = changed == ["enabled"]
            enabled_after = bool(after and after.get("enabled"))
            _audit_provider(
                user, provider_id=provider_id, before=before, after=after, conn=conn,
                event_type=("ai_provider.enabled" if enabled_after else "ai_provider.disabled") if toggled else "ai_provider.updated",
                summary=f"AI Provider {'enabled' if enabled_after else 'disabled'}: {(after or {}).get('name')}" if toggled else f"AI Provider updated: {(after or {}).get('name')} ({', '.join(changed)})",
                severity="high" if _HIGH_SEVERITY_FIELDS & set(changed) else "medium",
                details={"changed_fields": changed, "endpoint_changed": bool(endpoint_changed), "key_version": new_key_version},
            )
        conn.commit()
        if key_changed or endpoint_changed:
            ai_limits.reset_provider(provider_id)
        return _row_to_provider(cur.execute(_PROVIDER_SELECT + " WHERE id = ?", (provider_id,)).fetchone())

@router.delete("/{provider_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_provider(provider_id: str, user=Depends(require_ai_permission("ai.provider.manage"))):
    with get_db_connection() as conn:
        cur = conn.cursor()
        refs = cur.execute("SELECT COUNT(*) FROM ai_model WHERE provider_id = ?", (provider_id,)).fetchone()[0]
        if refs:
            raise HTTPException(status_code=409, detail={"code": "AI_PROVIDER_HAS_MODELS", "message": "该 Provider 仍关联模型，暂时不能删除。请先处理关联模型；如果只是暂时不用，可以直接停用 Provider。", "details": {"model_count": int(refs), "next_action": "disable_provider_or_remove_models"}})
        before = _provider_snapshot(conn, provider_id)
        cur.execute("DELETE FROM ai_provider WHERE id = ?", (provider_id,))
        if cur.rowcount == 0:
            raise HTTPException(status_code=404, detail="Provider not found")
        _audit_provider(user, event_type="ai_provider.deleted", provider_id=provider_id, severity="high", summary=f"AI Provider deleted: {(before or {}).get('name')}", before=before, conn=conn)
        conn.commit()
    return None

@router.get("/{provider_id}/delete-preview")
def provider_delete_preview(provider_id: str, user=Depends(require_ai_permission("ai.provider.manage"))):
    with get_db_connection() as conn:
        prov = conn.execute("SELECT id, name, enabled FROM ai_provider WHERE id = ?", (provider_id,)).fetchone()
        if not prov:
            raise HTTPException(status_code=404, detail="Provider not found")
        models = conn.execute("SELECT id, name, enabled FROM ai_model WHERE provider_id = ? ORDER BY priority DESC", (provider_id,)).fetchall()
        routes = conn.execute("SELECT scene, model_id, fallback_model_id FROM ai_model_route WHERE model_id IN (SELECT id FROM ai_model WHERE provider_id = ?) OR fallback_model_id IN (SELECT id FROM ai_model WHERE provider_id = ?)", (provider_id, provider_id)).fetchall()
    return {
        "provider_id": prov[0], "provider_name": prov[1], "enabled": bool(prov[2]),
        "model_count": len(models), "models": [{"id": r[0], "name": r[1], "enabled": bool(r[2])} for r in models],
        "route_count": len(routes), "routes": [{"scene": r[0], "model_id": r[1], "fallback_model_id": r[2]} for r in routes],
        "can_delete": not models and not routes,
    }

@router.post("/{provider_id}/rotate-key", response_model=AIProviderResponse)
def rotate_provider_key(provider_id: str, payload: ProviderKeyRotationRequest, user=Depends(require_ai_permission("ai.provider.manage"))):
    api_key = payload.api_key
    if not api_key or len(api_key) > 4096 or re.search(r"[\r\n]", api_key):
        raise HTTPException(status_code=400, detail="A valid API key is required")
    now_iso = _now_iso()
    _require_key_storage()
    with get_db_connection() as conn:
        row = conn.execute("SELECT id, name FROM ai_provider WHERE id = ?", (provider_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Provider not found")
        enc, masked, version = _store_new_key(conn, provider_id, api_key, actor=user.get("username", "admin"), reason="manual_rotation", now_iso=now_iso)
        conn.execute("UPDATE ai_provider SET api_key_encrypted = ?, api_key_masked = ?, adapter_key_version = ?, health_status = 'unknown', disabled_reason = NULL, updated_at = ? WHERE id = ?", (enc, masked, version, now_iso, provider_id))
        _audit_provider(user, event_type="ai_provider.key_rotated", provider_id=provider_id, severity="high", summary=f"AI Provider key rotated: {row[1]} (v{version})", details={"key_version": version}, conn=conn)
        conn.commit()
        ai_limits.reset_provider(provider_id)
        return _row_to_provider(conn.execute(_PROVIDER_SELECT + " WHERE id = ?", (provider_id,)).fetchone())

@router.post("/{provider_id}/invalidate-key", response_model=AIProviderResponse)
def invalidate_provider_key(provider_id: str, payload: ProviderKeyInvalidationRequest | None = None, user=Depends(require_ai_permission("ai.provider.manage"))):
    now_iso, reason = _now_iso(), (payload.reason if payload else "manual_invalidation")[:80]
    with get_db_connection() as conn:
        if not conn.execute("SELECT id FROM ai_provider WHERE id = ?", (provider_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Provider not found")
        active = conn.execute("SELECT key_version FROM ai_provider_key_rotation WHERE provider_id = ? AND status = 'active' ORDER BY key_version DESC LIMIT 1", (provider_id,)).fetchone()
        version = int(active[0]) if active else None
        _record_key_invalidation(conn, provider_id, user.get("username", "admin"), reason, now_iso, key_version=version)
        conn.execute("UPDATE ai_provider SET api_key_encrypted = NULL, api_key_masked = NULL, health_status = 'disabled', disabled_reason = ?, last_error_code = 'AI_KEY_INVALIDATED', updated_at = ? WHERE id = ?", (reason, now_iso, provider_id))
        _audit_provider(user, event_type="ai_provider.key_invalidated", provider_id=provider_id, severity="high", summary=f"AI Provider key invalidated ({reason})", details={"key_version": version, "reason": reason}, conn=conn)
        conn.commit()
        return _row_to_provider(conn.execute(_PROVIDER_SELECT + " WHERE id = ?", (provider_id,)).fetchone())

@router.get("/{provider_id}/key-history")
def provider_key_history(provider_id: str, user=Depends(require_ai_permission("ai.provider.manage"))):
    with get_db_connection() as conn:
        if not conn.execute("SELECT id FROM ai_provider WHERE id = ?", (provider_id,)).fetchone():
            raise HTTPException(status_code=404, detail="Provider not found")
        versions = conn.execute("SELECT key_version, status, api_key_masked, created_by, created_at, retired_at, invalidated_at, api_key_encrypted IS NOT NULL FROM ai_provider_key_rotation WHERE provider_id = ? ORDER BY key_version DESC LIMIT 50", (provider_id,)).fetchall()
        audit = conn.execute("SELECT key_version, action, actor_id, reason_code, created_at FROM ai_provider_key_audit WHERE provider_id = ? ORDER BY created_at DESC LIMIT 100", (provider_id,)).fetchall()
    return {
        "provider_id": provider_id, "retention_days": _history_retention_days(),
        "versions": [{"key_version": r[0], "status": r[1], "api_key_masked": r[2], "created_by": r[3], "created_at": r[4], "retired_at": r[5], "invalidated_at": r[6], "ciphertext_retained": bool(r[7])} for r in versions],
        "audit": [{"key_version": r[0], "action": r[1], "actor": r[2], "reason_code": r[3], "created_at": r[4]} for r in audit],
    }

@router.get("/{provider_id}/health")
def provider_health(provider_id: str, user=Depends(require_ai_permission("ai.view"))):
    with get_db_connection() as conn:
        row = conn.execute("SELECT id, name, health_status, last_health_check_at, last_success_at, last_error_code, last_error_at FROM ai_provider WHERE id = ?", (provider_id,)).fetchone()
    if not row:
        raise HTTPException(status_code=404, detail="Provider not found")
    return {"provider_id": row[0], "provider_name": row[1], "health_status": row[2] or "unknown", "last_health_check_at": row[3], "last_success_at": row[4], "last_error_code": row[5], "last_error_at": row[6]}

def _record_probe_health(provider_id: str, *, healthy: bool, error_code: str | None = None, record_error_at: bool = False) -> None:
    now_ts = _now_iso()
    with get_db_connection() as conn:
        if healthy:
            conn.execute("UPDATE ai_provider SET health_status = 'healthy', last_health_check_at = ?, last_success_at = ?, last_error_code = NULL, updated_at = ? WHERE id = ?", (now_ts, now_ts, now_ts, provider_id))
        elif record_error_at:
            conn.execute("UPDATE ai_provider SET health_status = 'unhealthy', last_health_check_at = ?, last_error_code = ?, last_error_at = ?, updated_at = ? WHERE id = ?", (now_ts, error_code, now_ts, now_ts, provider_id))
        else:
            conn.execute("UPDATE ai_provider SET health_status = 'unhealthy', last_health_check_at = ?, last_error_code = ?, updated_at = ? WHERE id = ?", (now_ts, error_code, now_ts, provider_id))
        conn.commit()

@router.post("/{provider_id}/test", response_model=AIProviderTestResponse)
async def test_provider_connection(provider_id: str, user=Depends(require_ai_permission("ai.provider.manage"))):
    with get_db_connection() as conn:
        cur = conn.cursor()
        row = cur.execute("SELECT id, name, provider_type, enabled, last_health_check_at, health_status FROM ai_provider WHERE id = ?", (provider_id,)).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail=f"Provider '{provider_id}' not found.")
        if not row[3]:
            return AIProviderTestResponse(success=False, latency_ms=0, message="provider is disabled", error_code="AI_PROVIDER_DISABLED", provider_id=provider_id, route_reason="explicit_provider_health_probe")
        if row[4]:
            try:
                elapsed = (datetime.now(timezone.utc) - datetime.fromisoformat(str(row[4]).replace("Z", "+00:00"))).total_seconds()
                if elapsed < max(0, int(getattr(settings, "AI_HEALTH_BACKOFF_SECONDS", 30))):
                    return AIProviderTestResponse(success=False, latency_ms=0, message="health probe backoff is active", model_tested=None, error_code="AI_HEALTH_BACKOFF", provider_id=provider_id, route_reason="explicit_provider_health_probe")
            except (TypeError, ValueError):
                pass
        model_row = cur.execute("SELECT id, model_code, model_type FROM ai_model WHERE provider_id = ? AND enabled = 1 ORDER BY is_default DESC, priority DESC LIMIT 1", (provider_id,)).fetchone()
    if not model_row:
        raise HTTPException(status_code=400, detail={"code": "AI_PROVIDER_NO_ENABLED_MODEL", "message": "Add or enable a model for this provider before testing connectivity."})
    started = datetime.now(timezone.utc)
    uid, tid = str(user.get("username") or "provider-test"), str(user.get("tenant_id") or "tenant-default")
    if str(model_row[2] or "").lower() == "embedding":
        from ai.services.model_health import check_model_health
        probe = await check_model_health(model_row[0], user_id=uid, tenant_id=tid)
        ok = bool(probe.get("success"))
        _record_probe_health(provider_id, healthy=ok, error_code=str(probe.get("error_code") or "AI_EMBEDDING_PROBE_FAILED"))
        return AIProviderTestResponse(success=ok, latency_ms=int(probe.get("latency_ms") or 0), message=str(probe.get("message") or ("embedding connection succeeded" if ok else "embedding probe failed")), model_tested=model_row[1], error_code=probe.get("error_code"))
    try:
        result = await llm_gateway.chat(scene="provider_test", model_id=model_row[0], messages=[{"role": "user", "content": "Reply with one short word: ok"}], user_id=uid, tenant_id=tid, max_tokens=64, data_classification="PUBLIC")
        _record_probe_health(provider_id, healthy=True)
        return AIProviderTestResponse(success=True, latency_ms=int((datetime.now(timezone.utc) - started).total_seconds() * 1000), message="provider connection succeeded through security gateway", model_tested=model_row[1], sample_response=str(result.get("content") or "")[:150], provider_id=provider_id, route_reason="explicit_provider_health_probe")
    except AIException as exc:
        _record_probe_health(provider_id, healthy=False, error_code=exc.code, record_error_at=True)
        return AIProviderTestResponse(success=False, latency_ms=int((datetime.now(timezone.utc) - started).total_seconds() * 1000), message="provider connection test blocked or failed", model_tested=model_row[1], error_code=exc.code, provider_id=provider_id, route_reason="explicit_provider_health_probe")
