"""FastAPI Router for AI Assistant Copilot, Natural Query, IP/MAC Location, and Knowledge Base."""
from __future__ import annotations
import json, logging, time
from typing import Any, Dict, List, Literal, Optional
from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict, Field
from core.context import request_id_var
from core.tenant_policy import tenant_id_for_write
from ai.gateway.exceptions import AISecurityBlockedException
from ai.security.classification import request_policy_findings
from ai.security.gateway import ai_security_gateway
from ai.security.permissions import require_ai_permission
from ai.security.sanitizer import sanitize_text
from ai.security.security_service import create_diagnostic_case, create_security_incident, handoff_case, record_feedback, record_security_event
from ai.services import copilot_scope
from ai.services.assistant import (
    _SSE_CONTEXT as _ASSISTANT_SSE_CONTEXT, _SSEEventContext as _AssistantSSEEventContext,
    _done_event as _assistant_done_event, _sse_event as _assistant_sse_event, ai_assistant_service,
)
from ai.services.sse_stream_registry import SSEStreamConflict, SSEStreamReplayExpired, event_payload, event_sequence, request_fingerprint, split_sse_events, sse_stream_registry
from ai.services.intent_parser import intent_parser
from ai.services.natural_query import natural_query_service
from ai.services.ip_troubleshooting import ip_troubleshooting_service
from ai.services.mac_troubleshooting import mac_troubleshooting_service
from ai.services.knowledge_service import KnowledgeDocumentActionError, knowledge_service
from ai.services.knowledge_export_service import KnowledgeExportError, knowledge_export_service
from ai.services.knowledge_bundle_import_service import KnowledgeBundleImportError, import_knowledge_bundle
from ai.services.metadata_confirmation_service import MetadataConfirmationError, preview_document_metadata, validate_metadata_confirmation
from ai.services.knowledge_reindex_service import knowledge_reindex_service
from ai.services.conversation_service import ConversationSecurityError, append_message, clear_clarification_state, get_context, set_clarification_state, set_conversation_model
from api.knowledge_contracts import (
    ChatHistoryMessage, CopilotContext, CopilotPlanItem, KnowledgeBaseCreateRequest, KnowledgeDirectoryCreateRequest,
    KnowledgeDirectoryRenameRequest, KnowledgeDocumentCreateRequest, KnowledgeMetadataPreviewRequest, KnowledgeReindexRequest, SearchContract,
)
from api.knowledge_response import DOCUMENT_SUMMARY_FIELDS, PaginationMeta, attach_pagination, project_summary_items

router = APIRouter(prefix="/assistant", tags=["AI Copilot & Knowledge"])
logger = logging.getLogger(__name__)
_SECURITY_BLOCK_MESSAGE = "请求被安全策略拦截，未执行任何设备操作。请减少敏感内容后重试。"
_SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
_RETRIEVAL_FILTER_KEYS = frozenset({
    "knowledge_scope", "directory_path", "vendor", "product_family", "product_series", "product_model",
    "os_family", "os_generation", "software_train", "software_release", "cli_platform", "document_category",
    "feature_domain", "feature", "subfeature", "risk_level", "verification_level", "rag_priority", "applicability",
})
_ROUTE_META_KEYS = (
    "intent", "clarification", "citations", "requested_model_id", "model_id", "provider_id", "route_reason",
    "fallback_used", "execution_mode", "external_egress", "input_tokens", "output_tokens", "cached_tokens",
    "latency_ms", "duration_ms", "token_source",
)

def _raise_structured_error(exc: Any) -> None:
    detail: dict[str, Any] = {"code": exc.code, "message": getattr(exc, "message", str(exc))}
    if getattr(exc, "details", None) is not None:
        detail["details"] = exc.details
    raise HTTPException(status_code=exc.status_code, detail=detail) from exc

def _security_block_result(*, request_id: str, code: str = "AI_SECURITY_SENSITIVE_DATA") -> dict[str, Any]:
    return {
        "answer": _SECURITY_BLOCK_MESSAGE, "intent": "security_violation", "facts_retrieved": False, "citations": [],
        "request_id": request_id, "security_result": "blocked", "security": {"decision": "block", "result_code": code},
        "error_code": code, "execution_mode": "local_security_block", "external_egress": False,
        "input_tokens": 0, "output_tokens": 0, "token_source": "local_zero", "fallback_used": False,
    }

def _knowledge_document_acl_context(user: dict[str, Any]) -> dict[str, Any]:
    user_id = str(user.get("id") or user.get("user_id") or "").strip()
    extra = user.get("roles") or []
    extra = [extra] if isinstance(extra, str) else (list(extra) if isinstance(extra, (list, tuple, set)) else [])
    roles = list(dict.fromkeys(str(v).strip() for v in [user.get("role"), *extra, user.get("role_profile")] if str(v or "").strip()))
    site_ids: set[str] = set()
    try:
        scope = copilot_scope.resolve_scope(user)
        if scope.site_ids is not None:
            site_ids.update(str(s).strip() for s in scope.site_ids if str(s).strip())
        if scope.site_ids is None and scope.device_group_ids is None:
            from database.core import get_db_connection
            clauses, params = (["COALESCE(s.tenant_id, 'tenant-default') = ?"], [scope.tenant_id]) if scope.tenant_id else ([], [])
            where = f" WHERE {' AND '.join(clauses)}" if clauses else ""
            with get_db_connection() as conn:
                rows = conn.execute("SELECT s.id FROM sites s" + where + " ORDER BY s.id", tuple(params)).fetchall()
            site_ids.update(str(r[0]).strip() for r in rows if r and r[0])
        elif scope.device_group_ids:
            from database.core import get_db_connection
            from services.rack_scope_service import device_scope_predicate
            scope_sql, scope_params = device_scope_predicate(scope, device_alias="d")
            clauses, params = ([f"({scope_sql})"] if scope_sql else []), list(scope_params)
            if scope.tenant_id:
                clauses.append("COALESCE(d.tenant_id, 'tenant-default') = ?")
                params.append(scope.tenant_id)
            where = " WHERE " + " AND ".join(clauses) if clauses else ""
            with get_db_connection() as conn:
                rows = conn.execute("SELECT DISTINCT NULLIF(BTRIM(COALESCE(d.site_id, '')), '') FROM devices d" + where + " ORDER BY 1", tuple(params)).fetchall()
            site_ids.update(str(r[0]).strip() for r in rows if r and r[0])
    except Exception as exc:
        logger.warning("Knowledge document asset scope lookup failed: %s", type(exc).__name__)
    return {"acl_user_id": user_id, "acl_roles": roles, "acl_site_ids": sorted(site_ids)}

async def _security_block_events(*, stream_state: Any, request_id: str, code: str) -> Any:
    token = _ASSISTANT_SSE_CONTEXT.set(_AssistantSSEEventContext(stream_state.stream_id, request_id))
    started_at = time.perf_counter()
    try:
        events = (
            _assistant_sse_event("error", {"code": code, "message": _SECURITY_BLOCK_MESSAGE, "retryable": False}),
            _assistant_done_event(started_at, extra={"finish_reason": "security_blocked", "security_result": "blocked", "external_egress": False, "execution_mode": "local_security_block", "input_tokens": 0, "output_tokens": 0, "token_source": "local_zero"}),
        )
        for ev in events:
            if sse_stream_registry.record(stream_state, ev):
                yield ev
        sse_stream_registry.complete(stream_state)
    finally:
        if stream_state.active:
            sse_stream_registry.close(stream_state)
        _ASSISTANT_SSE_CONTEXT.reset(token)

def _security_block_stream_response(*, stream_state: Any, request_id: str, code: str) -> StreamingResponse:
    return StreamingResponse(_security_block_events(stream_state=stream_state, request_id=request_id, code=code), media_type="text/event-stream", headers={**_SSE_HEADERS, "X-Stream-ID": stream_state.stream_id})

def _request_security_block(*, message: str, tenant_id: str) -> tuple[str, list[str]] | None:
    findings = request_policy_findings([{"role": "user", "content": message}], tenant_id=tenant_id)
    return ("AI_SECURITY_SENSITIVE_DATA", sorted({i.category for i in findings})) if findings else None

def _record_preflight_security_block(*, request_id: str, tenant_id: str, user_id: str, code: str, categories: list[str]) -> None:
    rid = request_id or "-"
    try:
        record_security_event(request_id=rid, tenant_id=tenant_id, user_id=user_id, policy_version=ai_security_gateway.policy.policy_version, classification="SECRET", data_region="unknown", decision="BLOCK", disposition="blocked", finding_categories=categories, error_code=code)
        create_security_incident(tenant_id=tenant_id, incident_type="policy_violation", severity="high", category="gateway", task_id=rid, request_id=rid, evidence={"request_id": rid, "classification": "SECRET", "decision": "BLOCK", "error_code": code, "finding_categories": categories})
    except Exception:
        return

class ClarificationAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")
    state_id: Optional[str] = Field(default=None, max_length=80)
    revision: Optional[int] = Field(default=None, ge=0, le=100_000)
    values: Dict[str, str] = Field(default_factory=dict, max_length=12)
    action: Literal["submit", "cancel"] = "submit"

class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(..., description="User question or prompt")
    history: Optional[List[ChatHistoryMessage]] = None
    conversation_id: Optional[str] = None
    model_id: Optional[str] = None
    context: CopilotContext = Field(default_factory=CopilotContext)
    clarification: Optional[ClarificationAnswer] = None
    stream_id: Optional[str] = Field(default=None, pattern=r"^[A-Za-z0-9_-]{8,128}$")
    last_event_id: Optional[int] = Field(default=None, ge=0, le=10_000_000)

class CopilotFeedbackRequest(BaseModel):
    conversation_id: str = Field(..., min_length=1, max_length=120)
    message_id: str = Field(..., min_length=1, max_length=120)
    rating: str = Field(..., pattern="^(positive|negative)$")
    reasons: List[str] = Field(default_factory=list, max_length=8)
    comment: str = Field(default="", max_length=500)

class DiagnosticCaseRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(..., min_length=1, max_length=160)
    symptom: str = Field(default="", max_length=2000)
    conversation_id: Optional[str] = Field(default=None, max_length=120)
    context: CopilotContext = Field(default_factory=CopilotContext)
    plan: List[CopilotPlanItem] = Field(default_factory=list, max_length=20)

class DiagnosticHandoffRequest(BaseModel):
    summary: str = Field(default="", max_length=2000)
    assignee: str = Field(default="", max_length=120)
    ticket_draft: str = Field(default="", max_length=3000)

class IPLocationRequest(BaseModel):
    ip: str = Field(..., description="Target IP Address to trace")

class MACLocationRequest(BaseModel):
    mac: str = Field(..., description="Target MAC Address to trace")

class RetrievalTestRequest(SearchContract):
    """Admin search contract with an explicit allowlisted filter object."""

class KnowledgeBatchDeleteRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    doc_ids: List[str] = Field(..., min_length=1, max_length=100)
    confirm: bool = Field(default=False, description="Explicit destructive-action confirmation")
    reason: str = Field(default="", max_length=1024)

class KnowledgeDocumentActionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    confirm: bool = Field(default=False, description="Explicit action confirmation")
    reason: str = Field(default="", max_length=1024)

class MCPJsonRpcRequest(BaseModel):
    jsonrpc: str = "2.0"
    id: Any = None
    method: str = Field(..., min_length=1, max_length=64)
    params: Dict[str, Any] = Field(default_factory=dict)

class OpsMemoryCreateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    title: str = Field(..., min_length=1, max_length=140)
    content: str = Field(..., min_length=1, max_length=1000)
    memory_type: Literal["semantic", "episodic"] = "semantic"
    entity_key: str = Field(default="global", max_length=120)
    tags: List[str] = Field(default_factory=list, max_length=10)
    related_entity: Optional[str] = Field(default=None, max_length=120)
    relation: Optional[str] = Field(default="related_to", max_length=40)

def _sync_clarification_state(*, conversation_id: str | None, tenant_id: str, user_id: str, result: Dict[str, Any], pending: Dict[str, Any] | None, cancel_requested: bool = False) -> None:
    if not conversation_id: return
    cur = pending if isinstance(pending, dict) else {}
    kw = dict(conversation_id=conversation_id, tenant_id=tenant_id, user_id=user_id, expected_revision=int(cur["revision"]) if cur.get("revision") is not None else None, expected_state_id=str(cur["state_id"]) if cur.get("state_id") else None)
    clar = result.get("clarification")
    try:
        if cancel_requested:
            clear_clarification_state(**kw)
        elif isinstance(clar, dict) and clar.get("required"):
            persisted = set_clarification_state(**kw, state=clar)
            result["clarification"] = persisted
            if isinstance(result.get("copilot"), dict):
                result["copilot"]["clarification"] = persisted
        elif cur and str(result.get("intent") or ""):
            clear_clarification_state(**kw)
    except (LookupError, RuntimeError, ValueError):
        return

async def _enforce_copilot_quota(user_id: str) -> None:
    from ai.security.rate_limit import ai_rate_limiter
    from core.config import settings as _settings
    limit = int(getattr(_settings, "AI_COPILOT_DAILY_REQUEST_LIMIT", 1000) or 0)
    if limit > 0:
        allowed, _ = await ai_rate_limiter.is_allowed_async(str(user_id or "anonymous"), "copilot", max_per_day=limit)
        if not allowed:
            raise HTTPException(status_code=429, detail={"code": "AI_QUOTA_EXCEEDED", "message": "今日 Copilot 使用次数已达上限，请明天再试。"})

def _load_assistant_conversation(req: ChatRequest, *, tenant_id: str, user_id: str, scope: Any, scope_hash: str, requested_model_id: Optional[str], model_selection_source: Optional[str], stream_state: Any = None) -> tuple[list[dict[str, Any]], Optional[Dict[str, Any]], Optional[str], Optional[str]]:
    ctx = get_context(conversation_id=req.conversation_id, tenant_id=tenant_id, user_id=user_id, authorization_scope_hash=scope_hash, hide_out_of_scope_assistant=copilot_scope.scope_is_restricted(scope))
    conv = ctx.get("conversation", {})
    pending = conv.get("pending_clarification")
    msgs = list(ctx["messages"])
    if stream_state is not None and stream_state.user_message_persisted and msgs and msgs[-1].get("role") == "user" and msgs[-1].get("content") == req.message:
        msgs = msgs[:-1]
    history = [{"role": i["role"], "content": i["content"]} for i in msgs]
    if not requested_model_id and conv.get("selected_model_id"):
        requested_model_id, model_selection_source = conv["selected_model_id"], "session_model"
    if stream_state is None or not stream_state.user_message_persisted:
        append_message(conversation_id=req.conversation_id, tenant_id=tenant_id, user_id=user_id, role="user", content=req.message, requested_model_id=requested_model_id)
        if stream_state is not None:
            stream_state.user_message_persisted = True
        if req.model_id:
            try: set_conversation_model(conversation_id=req.conversation_id, tenant_id=tenant_id, user_id=user_id, model_id=req.model_id, locked=True)
            except (RuntimeError, LookupError): pass
    return history, pending, requested_model_id, model_selection_source

def _doc_filter_params(
    source_type: Optional[str] = Query(default=None, max_length=64), search: str = Query(default="", max_length=200),
    directory_path: Optional[str] = Query(default=None, max_length=500), knowledge_scope: Optional[str] = Query(default=None, max_length=32),
    vendor: str = Query(default="", max_length=128), product_family: str = Query(default="", max_length=256),
    product_series: str = Query(default="", max_length=256), product_model: str = Query(default="", max_length=256),
    os_family: str = Query(default="", max_length=128), os_generation: str = Query(default="", max_length=128),
    software_train: str = Query(default="", max_length=128), software_release: str = Query(default="", max_length=128),
    cli_platform: str = Query(default="", max_length=128), document_category: str = Query(default="", max_length=128),
    feature_domain: str = Query(default="", max_length=128), status: str = Query(default="active", max_length=32),
    source_trust_level: str = Query(default="", max_length=32), metadata_governance_status: str = Query(default="", max_length=32),
) -> dict[str, Any]:
    return dict(source_type=source_type, search=search, directory_path=directory_path, knowledge_scope=knowledge_scope, vendor=vendor, product_family=product_family, product_series=product_series, product_model=product_model, os_family=os_family, os_generation=os_generation, software_train=software_train, software_release=software_release, cli_platform=cli_platform, document_category=document_category, feature_domain=feature_domain, status=status, source_trust_level=source_trust_level, metadata_governance_status=metadata_governance_status)

def _persist_assistant_reply(*, conversation_id: str, tenant_id: str, user_id: str, content: str, meta: Dict[str, Any], requested_model_id: Optional[str], scope_hash: str, include_cached: bool = False) -> Any:
    kw: dict[str, Any] = dict(
        conversation_id=conversation_id, tenant_id=tenant_id, user_id=user_id, role="assistant", content=content,
        citations=meta.get("citations") if isinstance(meta.get("citations"), list) else [],
        requested_model_id=meta.get("requested_model_id") or requested_model_id, actual_model_id=meta.get("model_id"),
        provider_id=meta.get("provider_id"), route_reason=meta.get("route_reason"), fallback_used=bool(meta.get("fallback_used")),
        execution_mode=meta.get("execution_mode"), external_egress=meta.get("external_egress"),
        input_tokens=meta.get("input_tokens"), output_tokens=meta.get("output_tokens"),
        latency_ms=meta.get("latency_ms") or (meta.get("duration_ms") if include_cached else None),
        token_source=meta.get("token_source"), authorization_scope_hash=scope_hash,
    )
    if include_cached:
        kw["cached_tokens"] = meta.get("cached_tokens")
    return append_message(**kw)

@router.post("/chat")
async def chat_assistant(req: ChatRequest, user=Depends(require_ai_permission("ai.copilot.use"))):
    user_id, tenant_id, request_id = user.get("username", "user"), user.get("tenant_id") or "tenant-default", request_id_var.get("-")
    scope = copilot_scope.resolve_scope(user)
    scope_hash = copilot_scope.scope_fingerprint(scope)
    history = [i.model_dump() for i in req.history] if req.history else None
    pending, req_model, sel_src = None, req.model_id, ("message_explicit_model" if req.model_id else None)
    if (blk := _request_security_block(message=req.message, tenant_id=tenant_id)):
        _record_preflight_security_block(request_id=request_id, tenant_id=tenant_id, user_id=str(user_id), code=blk[0], categories=blk[1])
        return _security_block_result(request_id=request_id, code=blk[0])
    await _enforce_copilot_quota(str(user_id))
    if req.conversation_id:
        try:
            history, pending, req_model, sel_src = _load_assistant_conversation(req, tenant_id=tenant_id, user_id=user_id, scope=scope, scope_hash=scope_hash, requested_model_id=req_model, model_selection_source=sel_src)
        except LookupError as exc: raise HTTPException(status_code=404, detail="conversation not found") from exc
        except ConversationSecurityError as exc: return _security_block_result(request_id=request_id, code=getattr(exc, "code", "AI_SECURITY_SENSITIVE_DATA"))
        except ValueError as exc: raise HTTPException(status_code=400, detail="message cannot be stored safely") from exc
    try:
        with copilot_scope.use_scope(scope):
            result = await ai_assistant_service.chat(
                req.message, history=history, user_id=user_id, tenant_id=tenant_id,
                roles=[str(user.get("role"))] if user.get("role") else [],
                site_ids=list(scope.site_ids) if scope.site_ids is not None else user.get("site_ids") or [],
                model_id=req_model, model_selection_source=sel_src,
                context={**req.context.model_dump(exclude_none=True), **({"conversation_id": req.conversation_id} if req.conversation_id else {})},
                request_id=request_id_var.get("-"), pending_clarification=pending,
                clarification_response=req.clarification.model_dump(exclude_none=True) if req.clarification else None,
            )
    except AISecurityBlockedException as exc:
        return _security_block_result(request_id=exc.request_id or request_id, code=exc.code)
    if req.conversation_id:
        _sync_clarification_state(conversation_id=req.conversation_id, tenant_id=tenant_id, user_id=user_id, result=result, pending=pending, cancel_requested=bool(req.clarification and req.clarification.action == "cancel"))
        try: _persist_assistant_reply(conversation_id=req.conversation_id, tenant_id=tenant_id, user_id=user_id, content=result.get("answer", ""), meta=result, requested_model_id=req_model, scope_hash=scope_hash)
        except (LookupError, ValueError): pass
    return result

@router.post("/chat-stream")
async def chat_assistant_stream(req: ChatRequest, user=Depends(require_ai_permission("ai.copilot.use"))):
    user_id, tenant_id = str(user.get("username") or "user"), str(user.get("tenant_id") or "tenant-default")
    history = [i.model_dump() for i in req.history] if req.history else None
    pending, req_model, sel_src = None, req.model_id, ("message_explicit_model" if req.model_id else None)
    scope = copilot_scope.resolve_scope(user)
    scope_hash = copilot_scope.scope_fingerprint(scope)
    fp = request_fingerprint({"message": req.message, "history": history or [], "authorized_scope": scope.cache_key, "role": user.get("role"), "conversation_id": req.conversation_id, "model_id": req.model_id, "context": req.context.model_dump(exclude_none=True), "clarification": req.clarification.model_dump(exclude_none=True) if req.clarification else None})
    try:
        stream_state = sse_stream_registry.open(stream_id=req.stream_id, tenant_id=tenant_id, user_id=user_id, fingerprint=fp, last_event_id=req.last_event_id or 0)
    except SSEStreamConflict as exc:
        raise HTTPException(status_code=409, detail={"code": SSEStreamConflict.code, "message": "stream 已被其他请求占用或请求范围不一致"}) from exc
    except SSEStreamReplayExpired as exc:
        raise HTTPException(status_code=409, detail={"code": SSEStreamReplayExpired.code, "message": "stream 重连位置已超出保留窗口，请重新发起请求"}) from exc
    if not stream_state.completed and (blk := _request_security_block(message=req.message, tenant_id=tenant_id)):
        rid = request_id_var.get("-") or "-"
        _record_preflight_security_block(request_id=rid, tenant_id=tenant_id, user_id=user_id, code=blk[0], categories=blk[1])
        return _security_block_stream_response(stream_state=stream_state, request_id=rid, code=blk[0])
    if not stream_state.completed and not stream_state.events and not req.last_event_id:
        try: await _enforce_copilot_quota(user_id)
        except HTTPException:
            sse_stream_registry.close(stream_state)
            raise
    if req.conversation_id and not stream_state.completed:
        try:
            history, pending, req_model, sel_src = _load_assistant_conversation(req, tenant_id=tenant_id, user_id=user_id, scope=scope, scope_hash=scope_hash, requested_model_id=req_model, model_selection_source=sel_src, stream_state=stream_state)
        except LookupError as exc:
            sse_stream_registry.close(stream_state)
            raise HTTPException(status_code=404, detail="conversation not found") from exc
        except ConversationSecurityError as exc:
            return _security_block_stream_response(stream_state=stream_state, request_id=request_id_var.get("-") or "-", code=getattr(exc, "code", "AI_SECURITY_SENSITIVE_DATA"))
        except ValueError as exc:
            sse_stream_registry.close(stream_state)
            raise HTTPException(status_code=400, detail="message cannot be stored safely") from exc

    async def events():
        route_meta: dict[str, Any] = {}
        last_eid = req.last_event_id or 0
        with copilot_scope.use_scope(scope):
            try:
                if stream_state.completed:
                    for ev in sse_stream_registry.replay(stream_state, after=last_eid):
                        yield ev.rstrip() + "\n\n"
                    sse_stream_registry.close(stream_state)
                    return
                async for event in ai_assistant_service.chat_stream(
                    req.message, history=history, user_id=user_id, tenant_id=tenant_id,
                    roles=[str(user.get("role"))] if user.get("role") else [],
                    site_ids=list(scope.site_ids) if scope.site_ids is not None else user.get("site_ids") or [],
                    model_id=req_model, model_selection_source=sel_src,
                    context={**req.context.model_dump(exclude_none=True), **({"conversation_id": req.conversation_id} if req.conversation_id else {})},
                    stream_id=stream_state.stream_id, request_id=request_id_var.get("-"),
                    pending_clarification=pending, clarification_response=req.clarification.model_dump(exclude_none=True) if req.clarification else None,
                ):
                    for part in split_sse_events(event):
                        seq, was_new, payload = event_sequence(part), sse_stream_registry.record(stream_state, part), event_payload(part)
                        if isinstance(payload, dict):
                            for k in _ROUTE_META_KEYS:
                                if payload.get(k) is not None: route_meta[k] = payload[k]
                        if seq is None:
                            if was_new: yield part.rstrip() + "\n\n"
                        elif seq[1] > last_eid:
                            yield stream_state.events.get(seq[1], part).rstrip() + "\n\n"
                if req.conversation_id:
                    _sync_clarification_state(conversation_id=req.conversation_id, tenant_id=tenant_id, user_id=user_id, result={"intent": route_meta.get("intent"), "clarification": route_meta.get("clarification")}, pending=pending, cancel_requested=bool(req.clarification and req.clarification.action == "cancel"))
                if req.conversation_id and stream_state.assistant_content and not stream_state.assistant_message_persisted:
                    try:
                        pmsg = _persist_assistant_reply(conversation_id=req.conversation_id, tenant_id=tenant_id, user_id=user_id, content=stream_state.assistant_content, meta=route_meta, requested_model_id=req_model, scope_hash=scope_hash, include_cached=True)
                        stream_state.assistant_message_persisted = True
                        if isinstance(pmsg, dict) and pmsg.get("id"):
                            yield f"data: {json.dumps({'type': 'persisted', 'assistant_message_id': pmsg['id'], 'conversation_id': req.conversation_id}, ensure_ascii=False)}\n\n"
                    except (LookupError, ValueError): pass
                sse_stream_registry.complete(stream_state)
            finally:
                if stream_state.active:
                    sse_stream_registry.close(stream_state)

    return StreamingResponse(events(), media_type="text/event-stream", headers={**_SSE_HEADERS, "X-Stream-ID": stream_state.stream_id})

@router.post("/feedback")
def submit_copilot_feedback(payload: CopilotFeedbackRequest, user=Depends(require_ai_permission("ai.copilot.feedback"))):
    try:
        return record_feedback(tenant_id=str(user.get("tenant_id") or "tenant-default"), conversation_id=payload.conversation_id, message_id=payload.message_id, user_id=str(user.get("username") or "anonymous"), rating=payload.rating, reasons=payload.reasons, comment=payload.comment)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="conversation message not found") from exc

@router.post("/cases")
def create_copilot_case(payload: DiagnosticCaseRequest, user=Depends(require_ai_permission("ai.assistant"))):
    try:
        return create_diagnostic_case(tenant_id=str(user.get("tenant_id") or "tenant-default"), user_id=str(user.get("username") or "anonymous"), title=payload.title, symptom=payload.symptom, conversation_id=payload.conversation_id, scope=payload.context.model_dump(exclude_none=True), plan=[i.model_dump(exclude_none=True) for i in payload.plan])
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="conversation not found") from exc

@router.post("/cases/{case_id}/handoff")
def handoff_copilot_case(case_id: str, payload: DiagnosticHandoffRequest, user=Depends(require_ai_permission("ai.assistant"))):
    try:
        return handoff_case(tenant_id=str(user.get("tenant_id") or "tenant-default"), case_id=case_id, user_id=str(user.get("username") or "anonymous"), handoff=payload.model_dump() if hasattr(payload, "model_dump") else payload.dict())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="diagnostic case not found") from exc

@router.post("/knowledge-retrieval-test")
def knowledge_retrieval_test(payload: RetrievalTestRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    metadata = intent_parser.parse_knowledge_metadata(payload.query)
    req_filters = {k: v for k, v in payload.filters.model_dump(exclude_none=True).items() if k in _RETRIEVAL_FILTER_KEYS}
    metadata.update({k: v for k, v in req_filters.items() if v not in (None, "", [], {})})
    result = ai_assistant_service.retrieve_knowledge(payload.query, {"knowledge_intent": metadata}, tenant_id=None, user_id=str(user.get("username") or ""), roles=[str(user.get("role"))] if user.get("role") else [], site_ids=user.get("site_ids") or [], request_id=request_id_var.get("-"))
    req_obj, res_obj = result.get("request"), result.get("resolution")
    res_data = res_obj.to_dict() if hasattr(res_obj, "to_dict") else dict(res_obj or {})
    final_chunks = [
        {"chunk_id": i.get("chunk_id"), "document_id": i.get("document_id"), "document_name": i.get("document_name"), "source": i.get("source"), "knowledge_source_type": i.get("knowledge_source_type"), "vendor": i.get("vendor"), "product_series": i.get("product_series"), "section": i.get("section"), "platform": i.get("platform"), "score": i.get("relevance_score"), "score_components": i.get("score_components"), "version_evidence": i.get("version_evidence"), "content": sanitize_text(str(i.get("content") or ""))[:12000], "context_chunk_ids": i.get("context_chunk_ids") or []}
        for i in (result.get("results") or [])[:20]
    ]
    return {
        "contract_version": "ret-admin-test-v1", "normalized_query": res_data.get("normalized_query"), "entities": res_data.get("metadata") or metadata,
        "filters": {k: getattr(req_obj, k, v) for k, v in req_filters.items()},
        "resolution": {"outcome": res_data.get("outcome"), "ambiguous": bool(res_data.get("ambiguous")), "candidates": res_data.get("candidates") or [], "platform_candidates": res_data.get("platform_candidates") or [], "match_method": res_data.get("match_method"), "match_score": res_data.get("match_score")},
        "final_chunks": final_chunks, "explanation": result.get("explanation") or {}, "debug": result.get("debug") or {}, "request_id": result.get("request_id") or request_id_var.get("-"),
    }

@router.post("/ip-location")
async def locate_ip(req: IPLocationRequest, user=Depends(require_ai_permission("ai.use"))):
    return await ip_troubleshooting_service.troubleshoot_ip(req.ip, user_id=user.get("username", "user"), tenant_id=None)

@router.post("/mac-location")
async def locate_mac(req: MACLocationRequest, user=Depends(require_ai_permission("ai.use"))):
    return await mac_troubleshooting_service.troubleshoot_mac(req.mac, user_id=user.get("username", "user"), tenant_id=None)

@router.get("/knowledge-bases")
def list_knowledge_bases(user=Depends(require_ai_permission("ai.view"))):
    return knowledge_service.list_knowledge_bases(tenant_id=None)

@router.post("/knowledge-bases")
def create_knowledge_base(payload: KnowledgeBaseCreateRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    return knowledge_service.create_knowledge_base(name=payload.name, description=payload.description, created_by=user.get("username", "admin"), tenant_id=tenant_id_for_write(user=user), acl=payload.acl)

@router.get("/knowledge-stats")
def get_knowledge_stats(user=Depends(require_ai_permission("ai.view"))):
    return knowledge_service.get_knowledge_stats(tenant_id=None)

@router.get("/knowledge-options")
def get_knowledge_options(user=Depends(require_ai_permission("ai.view"))):
    return knowledge_service.list_asset_vendor_platform_options()

@router.post("/knowledge-reindex")
def start_knowledge_reindex(payload: KnowledgeReindexRequest | None = None, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    payload = payload or KnowledgeReindexRequest()
    scope = {k: getattr(payload, k) for k in ("vendor", "directory_path", "document_id") if getattr(payload, k)}
    return knowledge_reindex_service.create_job(tenant_id=tenant_id_for_write(user=user), scope=scope, dry_run=payload.dry_run, run_async=payload.run_async, batch_size=payload.batch_size)

@router.get("/knowledge-reindex/{job_id}")
def get_knowledge_reindex_status(job_id: str, user=Depends(require_ai_permission("ai.view"))):
    st = knowledge_reindex_service.get_status(job_id)
    if not st: raise HTTPException(status_code=404, detail="reindex job not found")
    return st

@router.post("/knowledge-reindex/{job_id}/retry")
def retry_knowledge_reindex(job_id: str, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    try:
        if not knowledge_reindex_service.get_status(job_id): raise KeyError(job_id)
        return knowledge_reindex_service.retry(job_id, run_async=True)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="reindex job not found") from exc

@router.get("/knowledge-directories")
def list_knowledge_directories(user=Depends(require_ai_permission("ai.view"))):
    actor = user.get("username", "admin")
    kb = knowledge_service.get_or_create_default_knowledge_base(tenant_id=None, created_by=actor)
    return knowledge_service.list_knowledge_directories(knowledge_base_id=kb["id"], tenant_id=None, created_by=actor)

@router.post("/knowledge-directories")
def create_knowledge_directory(payload: KnowledgeDirectoryCreateRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    actor = user.get("username", "admin")
    try:
        kb = knowledge_service.get_or_create_default_knowledge_base(tenant_id=None, created_by=actor)
        return knowledge_service.create_knowledge_directory(knowledge_base_id=kb["id"], name=payload.name, parent_id=payload.parent_id, tenant_id=tenant_id_for_write(user=user), created_by=actor)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "KNOWLEDGE_DIRECTORY_INVALID", "message": "Knowledge directory name or parent is invalid"}) from exc

@router.patch("/knowledge-directories/{directory_id}")
def rename_knowledge_directory(directory_id: str, payload: KnowledgeDirectoryRenameRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    try: return knowledge_service.rename_knowledge_directory(directory_id=directory_id, name=payload.name, tenant_id=None)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail={"code": "KNOWLEDGE_DIRECTORY_INVALID", "message": "Knowledge directory name or scope is invalid"}) from exc

@router.delete("/knowledge-directories/{directory_id}")
def delete_knowledge_directory(directory_id: str, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    try: return knowledge_service.delete_knowledge_directory(directory_id=directory_id, tenant_id=None)
    except ValueError as exc:
        raise HTTPException(status_code=404, detail={"code": "KNOWLEDGE_DIRECTORY_NOT_FOUND", "message": "Knowledge directory was not found"}) from exc

@router.get("/documents")
def list_documents(filters: dict[str, Any] = Depends(_doc_filter_params), page: int = Query(default=1, ge=1), page_size: int = Query(default=20, ge=1, le=100), sort_by: str = Query(default="created_at", max_length=64), sort_order: str = Query(default="desc", pattern="^(?i:asc|desc)$"), user=Depends(require_ai_permission("ai.view"))):
    svc_filters = {k: v for k, v in filters.items() if k != "source_type"}
    result = knowledge_service.list_documents(knowledge_source_type=filters["source_type"], **svc_filters, page=page, page_size=page_size, sort_by=sort_by, sort_order=sort_order, tenant_id=None, **_knowledge_document_acl_context(user))
    norm_sort = sort_by.strip().lower() if sort_by.strip().lower() in {"created_at", "name", "vendor", "platform", "status", "chunk_count"} else "created_at"
    return attach_pagination(project_summary_items(result, item_key="items", fields=DOCUMENT_SUMMARY_FIELDS), PaginationMeta(page=int(result.get("page") or 1), page_size=int(result.get("page_size") or page_size), total=int(result.get("total") or 0), total_pages=int(result.get("total_pages") or 1), sort_by=norm_sort, sort_order="asc" if sort_order.strip().lower() == "asc" else "desc"), filters=filters)

@router.get("/knowledge-export")
def export_knowledge_documents(filters: dict[str, Any] = Depends(_doc_filter_params), user=Depends(require_ai_permission("ai.knowledge.manage"))):
    try:
        bundle = knowledge_export_service.build_export(tenant_id=None, **_knowledge_document_acl_context(user), **filters)
    except KnowledgeExportError as exc:
        _raise_structured_error(exc)
    return StreamingResponse(iter([bundle["content"]]), media_type="application/zip", headers={"Content-Disposition": f'attachment; filename="{bundle["filename"]}"', "Content-Length": str(len(bundle["content"])), "X-Knowledge-Export-Documents": str(bundle["document_count"]), "X-Knowledge-Export-Content-Bytes": str(bundle["content_bytes"]), "X-Knowledge-Export-Embeddings": "false"})

@router.get("/documents/facets")
def list_document_facets(source_type: Optional[str] = Query(default=None, max_length=64), directory_path: Optional[str] = Query(default=None, max_length=500), knowledge_scope: Optional[str] = Query(default=None, max_length=32), status: str = Query(default="active", max_length=32), vendor: Optional[str] = Query(default=None, max_length=128), product_family: Optional[str] = Query(default=None, max_length=128), product_series: Optional[str] = Query(default=None, max_length=128), metadata_governance_status: str = Query(default="", max_length=32), user=Depends(require_ai_permission("ai.view"))):
    return knowledge_service.list_document_facets(knowledge_source_type=source_type, directory_path=directory_path, knowledge_scope=knowledge_scope, status=status, vendor=vendor, product_family=product_family, product_series=product_series, metadata_governance_status=metadata_governance_status, tenant_id=None, **_knowledge_document_acl_context(user))

@router.post("/documents")
def add_document(payload: KnowledgeDocumentCreateRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    tenant_id = tenant_id_for_write(user=user)
    if payload.metadata_confirmation_token or payload.metadata_confirmed:
        try:
            validate_metadata_confirmation(user=user, token=payload.metadata_confirmation_token, confirmed=payload.metadata_confirmed, name=payload.name, content=payload.content, vendor=payload.vendor, platform=payload.platform, knowledge_source_type=payload.knowledge_source_type, source_trust_level=payload.source_trust_level, chunk_size=payload.chunk_size, metadata=payload.metadata)
        except MetadataConfirmationError as exc:
            _raise_structured_error(exc)
    kb_list = knowledge_service.list_knowledge_bases(tenant_id=None)
    kb_id = kb_list[0]["id"] if kb_list else knowledge_service.create_knowledge_base("Default KB", tenant_id=tenant_id)["id"]
    return knowledge_service.add_document_and_chunk(knowledge_base_id=kb_id, name=payload.name, content=payload.content, vendor=payload.vendor, platform=payload.platform, knowledge_source_type=payload.knowledge_source_type, tenant_id=tenant_id, acl=payload.acl, source_trust_level=payload.source_trust_level, chunk_size=payload.chunk_size, metadata=payload.metadata)

@router.post("/documents/import-bundle")
async def import_document_bundle(file: UploadFile = File(...), user=Depends(require_ai_permission("ai.knowledge.manage"))):
    max_bytes = 64 * 1024 * 1024
    content = await file.read(max_bytes + 1)
    if len(content) > max_bytes:
        raise HTTPException(status_code=413, detail={"code": "KNOWLEDGE_BUNDLE_TOO_LARGE", "message": "知识库导出包超过 64 MB 限制"})
    try:
        result = import_knowledge_bundle(content, tenant_id=tenant_id_for_write(user=user), request_id=request_id_var.get("-"))
    except KnowledgeBundleImportError as exc:
        _raise_structured_error(exc)
    except Exception as exc:
        raise HTTPException(status_code=500, detail={"code": "KNOWLEDGE_BUNDLE_IMPORT_FAILED", "message": "知识库导出包导入失败，已回滚全部变更"}) from exc
    return {"success": True, "data": result, "message": "知识库导出包已原子导入"}

@router.post("/documents/metadata-preview")
def preview_document_metadata_endpoint(payload: KnowledgeMetadataPreviewRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    try:
        preview = preview_document_metadata(user=user, name=payload.name, content=payload.content, vendor=payload.vendor, platform=payload.platform, knowledge_source_type=payload.knowledge_source_type, source_trust_level=payload.source_trust_level, chunk_size=payload.chunk_size, metadata=payload.metadata)
    except MetadataConfirmationError as exc:
        _raise_structured_error(exc)
    return {"success": True, "data": preview, "message": "Metadata preview ready for confirmation"}

@router.post("/clear-sample-knowledge")
def clear_sample_knowledge(user=Depends(require_ai_permission("ai.knowledge.manage"))):
    return knowledge_service.clear_sample_knowledge(tenant_id=None)

@router.get("/documents/{doc_id}")
def get_document_detail(doc_id: str, user=Depends(require_ai_permission("ai.view"))):
    doc = knowledge_service.get_document_detail(doc_id, tenant_id=None, **_knowledge_document_acl_context(user))
    if not doc: raise HTTPException(status_code=404, detail="文档不存在或无权查看")
    return doc

@router.get("/documents/{doc_id}/actions/impact")
def get_document_action_impact(doc_id: str, user=Depends(require_ai_permission("ai.view"))):
    try: return knowledge_service.get_document_action_impact(doc_id=doc_id, tenant_id=None, **_knowledge_document_acl_context(user))
    except KnowledgeDocumentActionError as exc: _raise_structured_error(exc)

def _execute_knowledge_document_action(doc_id: str, action: str, payload: KnowledgeDocumentActionRequest, user: Dict[str, Any]):
    try:
        return knowledge_service.execute_document_action(doc_id=doc_id, action=action, tenant_id=None, actor_id=user.get("id") or user.get("user_id") or user.get("username") or "system", actor_username=user.get("username") or "system", confirm=payload.confirm, reason=payload.reason)
    except KnowledgeDocumentActionError as exc:
        _raise_structured_error(exc)

@router.post("/documents/{doc_id}/actions/delete")
def delete_document_action(doc_id: str, payload: KnowledgeDocumentActionRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    return _execute_knowledge_document_action(doc_id, "delete", payload, user)

@router.post("/documents/{doc_id}/actions/disable")
def disable_document_action(doc_id: str, payload: KnowledgeDocumentActionRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    return _execute_knowledge_document_action(doc_id, "disable", payload, user)

@router.post("/documents/{doc_id}/actions/enable")
def enable_document_action(doc_id: str, payload: KnowledgeDocumentActionRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    return _execute_knowledge_document_action(doc_id, "enable", payload, user)

@router.post("/documents/{doc_id}/actions/reparse")
def reparse_document_action(doc_id: str, payload: KnowledgeDocumentActionRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    return _execute_knowledge_document_action(doc_id, "reparse", payload, user)

@router.post("/documents/{doc_id}/actions/rechunk")
def rechunk_document_action(doc_id: str, payload: KnowledgeDocumentActionRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    return _execute_knowledge_document_action(doc_id, "rechunk", payload, user)

@router.post("/documents/{doc_id}/actions/reindex")
def reindex_document_action(doc_id: str, payload: KnowledgeDocumentActionRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    return _execute_knowledge_document_action(doc_id, "reindex", payload, user)

@router.delete("/documents/{doc_id}")
def delete_document(doc_id: str, payload: Optional[KnowledgeDocumentActionRequest] = None, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    if payload is None:
        raise HTTPException(status_code=409, detail={"code": "KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED", "message": "use POST /documents/{id}/actions/delete with confirm=true"})
    return _execute_knowledge_document_action(doc_id, "delete", payload, user)

@router.post("/documents/batch-delete")
def batch_delete_documents(payload: KnowledgeBatchDeleteRequest, user=Depends(require_ai_permission("ai.knowledge.manage"))):
    if not payload.confirm:
        raise HTTPException(status_code=409, detail={"code": "KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED", "message": "explicit confirmation is required for batch deletion"})
    actions = []
    actor_id, actor_user = user.get("id") or user.get("user_id") or user.get("username") or "system", user.get("username") or "system"
    for doc_id in payload.doc_ids:
        try:
            actions.append(knowledge_service.execute_document_action(doc_id=doc_id, action="delete", tenant_id=None, actor_id=actor_id, actor_username=actor_user, confirm=True, reason=payload.reason or "confirmed batch delete"))
        except KnowledgeDocumentActionError as exc:
            if exc.code == "KNOWLEDGE_DOCUMENT_NOT_FOUND": continue
            _raise_structured_error(exc)
    return {"deleted_count": len(actions), "requested": len(payload.doc_ids), "actions": actions}

@router.get("/tools")
def get_copilot_tools(user=Depends(require_ai_permission("ai.copilot.use"))):
    from ai.mcp import list_copilot_tools
    return {"tools": list_copilot_tools(), "mcp_endpoint": None if user.get("role") == "Viewer" else "/api/ai/assistant/mcp"}

@router.post("/mcp")
async def handle_mcp_jsonrpc(payload: MCPJsonRpcRequest, user=Depends(require_ai_permission("ai.assistant"))):
    from ai.mcp import call_mcp_tool, list_mcp_tools
    req_id, method = payload.id, payload.method.strip()
    if method == "initialize":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"protocolVersion": "2024-11-05", "serverInfo": {"name": "nexora-builtin-mcp", "version": "1.0.0"}, "capabilities": {"tools": {}}}}
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": list_mcp_tools()}}
    if method == "tools/call":
        args = payload.params.get("arguments")
        try:
            data = await call_mcp_tool(str(payload.params.get("name") or "").strip(), args if isinstance(args, dict) else {}, tenant_id=user.get("tenant_id") if isinstance(user, dict) else None, actor=user if isinstance(user, dict) else None)
        except KeyError as exc:
            return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": str(exc)}}
        return {"jsonrpc": "2.0", "id": req_id, "result": {"content": [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}], "isError": False}}
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": -32601, "message": f"Unsupported MCP method: {method}"}}

@router.post("/attachments/parse")
async def parse_copilot_attachment_file(file: UploadFile = File(...), user=Depends(require_ai_permission("ai.copilot.use"))):
    from ai.services.document_security_scan import scan_document_security
    from services.document_parser_adapters import ParsedBlock, ParsedDocument
    from ai.services.document_parser import DocumentParseError, parse_uploaded_document
    del user
    try:
        parsed = parse_uploaded_document(file.filename or "attachment", await file.read())
    except DocumentParseError as exc:
        raise HTTPException(status_code=400, detail={"code": "ATTACHMENT_PARSE_ERROR", "message": str(exc)}) from exc
    doc = ParsedDocument(format=parsed["extension"].lstrip(".") or "txt", text=parsed["text"], blocks=(ParsedBlock(text=parsed["text"]),), metadata={"filename": parsed["filename"]}, parser_name="copilot-attachment-local", parser_version="1")
    try:
        scan = scan_document_security(doc)
    except Exception:
        raise HTTPException(status_code=403, detail={"code": "AI_ATTACHMENT_BLOCKED", "message": "附件未通过安全预检，已阻止进入 AI 上下文。"})
    reason_codes, findings = list(getattr(scan, "reason_codes", ()) or ()), list(getattr(scan, "findings", ()) or ())
    if any(str(getattr(f, "category", "") or "").lower() in {"private_key", "credential_leak", "secret_key"} or "PRIVATE_KEY" in str(getattr(f, "code", "") or "").upper() for f in findings):
        raise HTTPException(status_code=403, detail={"code": "AI_ATTACHMENT_BLOCKED", "message": f"附件包含私钥或高敏凭据（{', '.join(reason_codes[:3]) if reason_codes else 'SECRET'}），已被安全策略拦截。请移除私钥/明文密码后重试。"})
    needs_redact = bool(scan.quarantined or reason_codes)
    safe_text = sanitize_text(parsed["text"]) if needs_redact else parsed["text"]
    return {"filename": parsed["filename"], "extension": parsed["extension"], "size_bytes": parsed["size_bytes"], "char_count": len(safe_text), "truncated": parsed["truncated"], "decision": "MINIMIZE" if needs_redact else "ALLOW", "user_message": "附件已自动脱敏并通过安全预检" if needs_redact else "附件已解析并通过安全预检", "text": safe_text}

@router.get("/memories")
def list_ops_memories(memory_type: Optional[str] = Query(default=None), limit: int = Query(default=50, ge=1, le=200), user=Depends(require_ai_permission("ai.assistant"))):
    from ai.services.memory_graph import list_memory_nodes
    items = list_memory_nodes(tenant_id=str(user.get("tenant_id") or "tenant-default"), memory_type=memory_type, limit=limit)
    return {"items": items, "total": len(items)}

@router.post("/memories")
def create_ops_memory(req: OpsMemoryCreateRequest, user=Depends(require_ai_permission("ai.memory.manage"))):
    from ai.services.memory_graph import save_memory_node
    rel = [(req.relation or "related_to", req.related_entity)] if req.related_entity else []
    try:
        return save_memory_node(title=req.title, content=req.content, memory_type=req.memory_type, entity_key=req.entity_key, tags=req.tags, tenant_id=str(user.get("tenant_id") or "tenant-default"), created_by=str(user.get("username") or "operator"), related_entities=rel)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

@router.post("/memories/{memory_id}/reinforce")
def reinforce_ops_memory(memory_id: str, user=Depends(require_ai_permission("ai.memory.manage"))):
    from ai.services.memory_graph import reinforce_memory_node
    if not reinforce_memory_node(memory_id, tenant_id=str(user.get("tenant_id") or "tenant-default")):
        raise HTTPException(status_code=404, detail="memory not found")
    return {"status": "reinforced", "id": memory_id}

@router.delete("/memories/{memory_id}")
def remove_ops_memory(memory_id: str, user=Depends(require_ai_permission("ai.memory.manage"))):
    from ai.services.memory_graph import delete_memory_node
    if not delete_memory_node(memory_id, tenant_id=str(user.get("tenant_id") or "tenant-default")):
        raise HTTPException(status_code=404, detail="memory not found")
    return {"status": "deleted", "id": memory_id}
