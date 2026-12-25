"""Tenant-scoped conversation and task state for the V1 AI contract."""
from __future__ import annotations
import json, logging, uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Mapping
from psycopg2.errors import UndefinedColumn
from database.core import get_db_connection
from ai.security import field_crypto
from ai.security.classification import DataLevel, classify_text, redact_secrets
from ai.security.minimizer import minimize
from ai.security.tokenization import opaque_user_id, token_vault, tokenize_text

logger = logging.getLogger(__name__)
TASK_TERMINAL_STATES = frozenset({"completed", "failed", "cancelled", "timeout", "budget_exceeded", "step_limit"})
TASK_ACTIVE_STATES = frozenset({"queued", "running", "cancelling"})
_ALLOWED_EXECUTION_MODES = frozenset({
    "local_knowledge", "local_operation", "local_clarification", "local_sensitive_identifier",
    "local_security_block", "provider_generated", "local_fallback", "legacy_unknown",
})
_ALLOWED_CLAR_KEYS = frozenset({
    "required", "state_id", "revision", "request_kind", "risk", "reason_code", "missing_fields",
    "recognized_fields", "question", "options", "allow_free_text", "allow_generic_reference",
    "retrieval_allowed", "expires_at", "intent", "risk_level", "requires_confirmation",
})
_SECRET_MARKERS = ("password", "private key", "snmp community", "api_key", "token=")


class ConversationSecurityError(ValueError):
    """Raised when user content cannot be retained in conversation history."""
    code = "AI_SECURITY_SENSITIVE_DATA"


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _owner(user_id: str, tenant_id: str, task_id: str = "conversation-owner") -> str:
    return opaque_user_id(user_id, tenant_id=tenant_id, task_id=task_id)


def _row_has(row: Any, key: str) -> bool:
    try:
        return key in row.keys()
    except AttributeError:
        return False


def _decode_clarification_state(value: Any) -> dict[str, Any]:
    if isinstance(value, Mapping):
        return dict(value)
    if isinstance(value, str):
        try:
            parsed = json.loads(value or "{}")
            return dict(parsed) if isinstance(parsed, Mapping) else {}
        except (TypeError, ValueError):
            return {}
    return {}


def _clarification_state_expired(state: Mapping[str, Any] | None) -> bool:
    expires_at = str((state or {}).get("expires_at") or "").strip()
    if not expires_at:
        return False
    try:
        return datetime.fromisoformat(expires_at.replace("Z", "+00:00")) <= datetime.now(timezone.utc)
    except ValueError:
        return True


def _safe_clarification_state(value: Mapping[str, Any] | None) -> dict[str, Any]:
    """Keep only bounded, policy-generated clarification metadata at rest."""
    source, state = dict(value or {}), {}
    for key in _ALLOWED_CLAR_KEYS & set(source):
        item = source[key]
        if key == "missing_fields" and isinstance(item, (list, tuple)):
            state[key] = [str(e)[:80] for e in list(item)[:12] if str(e).strip()]
        elif key == "recognized_fields" and isinstance(item, Mapping):
            state[key] = {str(k)[:64]: str(v)[:160] for k, v in list(item.items())[:12] if str(k).strip() and str(v).strip()}
        elif key == "options" and isinstance(item, (list, tuple)):
            state[key] = [{"field": str(o.get("field") or "")[:64], "value": str(o.get("value"))[:96], "label": str(o.get("label"))[:160]} for o in list(item)[:12] if isinstance(o, Mapping) and str(o.get("value") or "").strip()]
        elif key in {"required", "requires_confirmation"}:
            state[key] = bool(item)
        elif key == "revision":
            try:
                state[key] = max(0, int(item))
            except (TypeError, ValueError):
                state[key] = 0
        elif key not in {"missing_fields", "recognized_fields", "options"}:
            state[key] = item if isinstance(item, bool) else str(item)[:600]
    encoded = json.dumps(state, ensure_ascii=False, separators=(",", ":"))
    if len(encoded) > 12000:
        raise ValueError("clarification state is too large")
    if any(m in encoded.lower() for m in _SECRET_MARKERS):
        raise ValueError("clarification state contains prohibited secret markers")
    return state


def _readable_message_content(content: str) -> str:
    text, _ = redact_secrets(str(content or "")[:200_000])
    findings = classify_text(text)
    if any(item.level >= DataLevel.L4_PROHIBITED for item in findings):
        raise ConversationSecurityError("message contains prohibited secret or full configuration data")
    return str(minimize(text, max_text_chars=8000)) if any(item.level >= DataLevel.L3_SENSITIVE for item in findings) else text


def _safe_title(title: Any, *, default: str = "") -> str:
    text, _ = redact_secrets(str(title or "").strip())
    return text[:200] or default


def _message_context(conversation_id: str) -> str:
    return f"ai_messages:{conversation_id}"


def _stored_message_content(text: str, *, tenant_id: str, scope_id: str, role: str) -> str:
    if field_crypto.available():
        return field_crypto.encrypt_field(text, context=_message_context(scope_id))
    return text if role == "assistant" else tokenize_text(text, tenant_id=tenant_id, task_id=scope_id, vault=token_vault)


def _read_message_content(stored: Any, *, tenant_id: str, conversation_id: str) -> str:
    value = str(stored or "")
    if field_crypto.is_encrypted(value):
        try:
            return field_crypto.decrypt_field(value, context=_message_context(conversation_id))
        except field_crypto.FieldDecryptError:
            return "[消息内容无法解密：请检查主密钥配置]"
    return token_vault.resolve_text(value, tenant_id=tenant_id, task_id=conversation_id)


def _get_conversation(conn: Any, conversation_id: str, *, tenant_id: str, user_id: str) -> Any:
    return conn.execute("SELECT * FROM ai_conversations WHERE id = ? AND tenant_id = ? AND user_id_opaque = ?", (conversation_id, tenant_id, _owner(user_id, tenant_id))).fetchone()


def _locked_conversation(conn: Any, conversation_id: str, *, tenant_id: str, user_id: str) -> Any:
    opaque = _owner(user_id, tenant_id)
    try:
        return conn.execute("SELECT * FROM ai_conversations WHERE id = ? AND tenant_id = ? AND user_id_opaque = ? FOR UPDATE", (conversation_id, tenant_id, opaque)).fetchone()
    except Exception:
        return conn.execute("SELECT * FROM ai_conversations WHERE id = ? AND tenant_id = ? AND user_id_opaque = ?", (conversation_id, tenant_id, opaque)).fetchone()


def _conversation_result(row: Any) -> dict[str, Any]:
    keys = row.keys()
    result: dict[str, Any] = {
        "id": row["id"], "tenant_id": row["tenant_id"], "title": _safe_title(row["title"]), "status": row["status"],
        "context_budget": int(row["context_budget"] or 8192), "created_at": row["created_at"], "updated_at": row["updated_at"],
        "selected_model_id": row["selected_model_id"] if "selected_model_id" in keys else None,
        "model_locked": bool(row["model_locked"]) if "model_locked" in keys and row["model_locked"] is not None else False,
        "pending_clarification": None,
    }
    if _row_has(row, "clarification_state_json"):
        state = _decode_clarification_state(row["clarification_state_json"])
        if state.get("required") and not _clarification_state_expired(state):
            result["pending_clarification"] = state
    if _row_has(row, "clarification_state_version"):
        result["clarification_state_version"] = int(row["clarification_state_version"] or 0)
    return result


def _clarification_guard(conn: Any, conversation_id: str, tenant_id: str, user_id: str, expected_revision: int | None, expected_state_id: str | None) -> tuple[Any, dict[str, Any], int]:
    conv = _locked_conversation(conn, conversation_id, tenant_id=tenant_id, user_id=user_id)
    if not conv:
        raise LookupError("conversation not found")
    if not _row_has(conv, "clarification_state_json") or not _row_has(conv, "clarification_state_version"):
        return conv, {}, -1
    cur_state = _decode_clarification_state(conv["clarification_state_json"])
    cur_rev = int(conv["clarification_state_version"] or 0)
    if expected_revision is not None and cur_rev != int(expected_revision):
        raise RuntimeError("clarification state revision conflict")
    if expected_state_id and str(cur_state.get("state_id") or "") != str(expected_state_id):
        raise RuntimeError("clarification state identity conflict")
    return conv, cur_state, cur_rev


def _task_exec(conn: Any, sql: str, params: tuple[Any, ...]) -> Any:
    try:
        return conn.execute(sql, params)
    except Exception as exc:
        conn.rollback()
        raise RuntimeError("task execution guards require m0147") from exc


def create_conversation(*, tenant_id: str, user_id: str, title: str | None = None, context_budget: int = 8192, selected_model_id: str | None = None, model_locked: bool = False) -> dict[str, Any]:
    cid, now, safe_title, budget, owner = f"conv_{uuid.uuid4().hex[:20]}", _now(), _safe_title(title), max(4096, min(int(context_budget), 131072)), _owner(user_id, tenant_id)
    attempts = (
        ("INSERT INTO ai_conversations (id, tenant_id, user_id_opaque, title, status, context_budget, selected_model_id, model_locked, clarification_state_json, clarification_state_version, clarification_updated_at, created_at, updated_at) VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, 0, NULL, ?, ?)", (cid, tenant_id, owner, safe_title, budget, selected_model_id, int(model_locked), "{}", now, now)),
        ("INSERT INTO ai_conversations (id, tenant_id, user_id_opaque, title, status, context_budget, selected_model_id, model_locked, created_at, updated_at) VALUES (?, ?, ?, ?, 'active', ?, ?, ?, ?, ?)", (cid, tenant_id, owner, safe_title, budget, selected_model_id, int(model_locked), now, now)),
        ("INSERT INTO ai_conversations (id, tenant_id, user_id_opaque, title, status, context_budget, created_at, updated_at) VALUES (?, ?, ?, ?, 'active', ?, ?, ?)", (cid, tenant_id, owner, safe_title, budget, now, now)),
    )
    with get_db_connection() as conn:
        for idx, (sql, params) in enumerate(attempts):
            try:
                conn.execute(sql, params)
                break
            except Exception:
                if idx == len(attempts) - 1:
                    raise
                conn.rollback()
        conn.commit()
    return {"id": cid, "tenant_id": tenant_id, "title": safe_title, "status": "active", "context_budget": budget, "selected_model_id": selected_model_id, "model_locked": model_locked, "created_at": now, "updated_at": now}


def list_conversations(*, tenant_id: str, user_id: str, page: int = 1, page_size: int = 20, include_archived: bool = False, search: str = "") -> dict[str, Any]:
    page, page_size = max(1, int(page)), max(1, min(int(page_size), 100))
    opaque, status_clause, norm = _owner(user_id, tenant_id), ("" if include_archived else " AND status = 'active'"), str(search or "").strip()[:200]
    search_clause, search_params = "", []
    if norm:
        needle, matched = norm.lower(), []
        with get_db_connection() as conn:
            for cand in conn.execute(f"SELECT id, title FROM ai_conversations WHERE tenant_id = ? AND user_id_opaque = ?{status_clause} ORDER BY updated_at DESC LIMIT 300", (tenant_id, opaque)).fetchall():
                if needle in _safe_title(cand["title"]).lower():
                    matched.append(cand["id"])
                    continue
                msgs = conn.execute("SELECT content_safe FROM ai_messages WHERE conversation_id = ? ORDER BY sequence_no DESC LIMIT 200", (cand["id"],)).fetchall()
                if any(needle in _read_message_content(r["content_safe"] if _row_has(r, "content_safe") else "", tenant_id=tenant_id, conversation_id=cand["id"]).lower() for r in msgs):
                    matched.append(cand["id"])
        if not matched:
            return {"items": [], "total": 0, "page": page, "page_size": page_size, "search": norm}
        search_clause, search_params = f" AND id IN ({', '.join('?' for _ in matched)})", matched
    with get_db_connection() as conn:
        total = conn.execute(f"SELECT COUNT(*) AS c FROM ai_conversations WHERE tenant_id = ? AND user_id_opaque = ?{status_clause}{search_clause}", (tenant_id, opaque, *search_params)).fetchone()["c"]
        rows = conn.execute(f"SELECT id, tenant_id, title, status, context_budget, selected_model_id, model_locked, created_at, updated_at FROM ai_conversations WHERE tenant_id = ? AND user_id_opaque = ?{status_clause}{search_clause} ORDER BY updated_at DESC LIMIT ? OFFSET ?", (tenant_id, opaque, *search_params, page_size, (page - 1) * page_size)).fetchall()
    items = [{**dict(r), "title": _safe_title(dict(r).get("title"))} for r in rows]
    return {"items": items, "total": int(total or 0), "page": page, "page_size": page_size, "search": norm}


def set_conversation_model(*, conversation_id: str, tenant_id: str, user_id: str, model_id: str, locked: bool = True) -> dict[str, Any]:
    with get_db_connection() as conn:
        if not _get_conversation(conn, conversation_id, tenant_id=tenant_id, user_id=user_id):
            raise LookupError("conversation not found")
        try:
            conn.execute("UPDATE ai_conversations SET selected_model_id = ?, model_locked = ?, updated_at = ? WHERE id = ?", (model_id, int(locked), _now(), conversation_id))
        except Exception as exc:
            raise RuntimeError("conversation model persistence requires m0139") from exc
        conn.commit()
        return _conversation_result(conn.execute("SELECT * FROM ai_conversations WHERE id = ?", (conversation_id,)).fetchone())


def set_clarification_state(*, conversation_id: str, tenant_id: str, user_id: str, state: Mapping[str, Any], expected_revision: int | None = None, expected_state_id: str | None = None) -> dict[str, Any]:
    """Persist one bounded pending clarification with optimistic concurrency."""
    safe_state, now = _safe_clarification_state(state), _now()
    with get_db_connection() as conn:
        _, cur_state, cur_rev = _clarification_guard(conn, conversation_id, tenant_id, user_id, expected_revision, expected_state_id)
        if cur_rev < 0:
            raise RuntimeError("clarification state persistence requires m0197")
        if _clarification_state_expired(cur_state):
            cur_state = {}
        next_rev = cur_rev + 1
        safe_state.update({"state_id": str(safe_state.get("state_id") or cur_state.get("state_id") or f"clar_{uuid.uuid4().hex[:20]}")[:80], "revision": next_rev, "required": True})
        result = conn.execute(
            "UPDATE ai_conversations SET clarification_state_json = ?, clarification_state_version = ?, clarification_updated_at = ?, updated_at = ? WHERE id = ? AND tenant_id = ? AND user_id_opaque = ? AND clarification_state_version = ?",
            (json.dumps(safe_state, ensure_ascii=False, separators=(",", ":")), next_rev, now, now, conversation_id, tenant_id, _owner(user_id, tenant_id), cur_rev),
        )
        if int(getattr(result, "rowcount", 1) or 0) != 1:
            conn.rollback()
            raise RuntimeError("clarification state revision conflict")
        conn.commit()
    return safe_state


def clear_clarification_state(*, conversation_id: str, tenant_id: str, user_id: str, expected_revision: int | None = None, expected_state_id: str | None = None) -> None:
    """Clear pending clarification state after resolution, cancel, or topic change."""
    now = _now()
    with get_db_connection() as conn:
        _, _, cur_rev = _clarification_guard(conn, conversation_id, tenant_id, user_id, expected_revision, expected_state_id)
        if cur_rev < 0:
            return
        result = conn.execute(
            "UPDATE ai_conversations SET clarification_state_json = ?, clarification_state_version = ?, clarification_updated_at = ?, updated_at = ? WHERE id = ? AND clarification_state_version = ?",
            ("{}", cur_rev + 1, now, now, conversation_id, cur_rev),
        )
        if int(getattr(result, "rowcount", 1) or 0) != 1:
            conn.rollback()
            raise RuntimeError("clarification state revision conflict")
        conn.commit()


def _mutate_conversation(conversation_id: str, tenant_id: str, user_id: str, fn: Any) -> dict[str, Any]:
    with get_db_connection() as conn:
        if not _get_conversation(conn, conversation_id, tenant_id=tenant_id, user_id=user_id):
            raise LookupError("conversation not found")
        fn(conn)
        conn.commit()
        return _conversation_result(_get_conversation(conn, conversation_id, tenant_id=tenant_id, user_id=user_id))


def rename_conversation(*, conversation_id: str, tenant_id: str, user_id: str, title: str) -> dict[str, Any]:
    return _mutate_conversation(conversation_id, tenant_id, user_id, lambda conn: conn.execute("UPDATE ai_conversations SET title = ?, updated_at = ? WHERE id = ?", (_safe_title(title, default="新对话"), _now(), conversation_id)))


def archive_conversation(*, conversation_id: str, tenant_id: str, user_id: str, archived: bool = True) -> dict[str, Any]:
    status, now = ("archived" if archived else "active"), _now()

    def _op(conn: Any) -> None:
        try:
            conn.execute("UPDATE ai_conversations SET status = ?, clarification_state_json = '{}', clarification_updated_at = ?, updated_at = ? WHERE id = ?", (status, now, now, conversation_id))
        except Exception:
            conn.rollback()
            conn.execute("UPDATE ai_conversations SET status = ?, updated_at = ? WHERE id = ?", (status, now, conversation_id))

    return _mutate_conversation(conversation_id, tenant_id, user_id, _op)


def delete_conversation(*, conversation_id: str, tenant_id: str, user_id: str) -> bool:
    with get_db_connection() as conn:
        if not _get_conversation(conn, conversation_id, tenant_id=tenant_id, user_id=user_id):
            raise LookupError("conversation not found")
        result = conn.execute("DELETE FROM ai_conversations WHERE id = ?", (conversation_id,))
        conn.commit()
    return bool(result.rowcount)


def clear_messages(*, conversation_id: str, tenant_id: str, user_id: str) -> dict[str, Any]:
    now = _now()

    def _op(conn: Any) -> None:
        conn.execute("DELETE FROM ai_messages WHERE conversation_id = ?", (conversation_id,))
        try:
            conn.execute("UPDATE ai_conversations SET clarification_state_json = '{}', clarification_state_version = clarification_state_version + 1, clarification_updated_at = ?, updated_at = ? WHERE id = ?", (now, now, conversation_id))
        except Exception:
            conn.rollback()
            conn.execute("UPDATE ai_conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))

    return _mutate_conversation(conversation_id, tenant_id, user_id, _op)


def import_messages(*, conversation_id: str, tenant_id: str, user_id: str, messages: list[dict[str, Any]]) -> dict[str, Any]:
    """Safely migrate legacy browser messages into a server conversation."""
    imported = skipped = 0
    for item in list(messages or [])[:200]:
        role = str(item.get("role") or "")
        if role not in {"user", "assistant"}:
            skipped += 1
            continue
        try:
            append_message(conversation_id=conversation_id, tenant_id=tenant_id, user_id=user_id, role=role, content=str(item.get("content") or "")[:200_000])
            imported += 1
        except ValueError:
            skipped += 1
    with get_db_connection() as conn:
        conv = _get_conversation(conn, conversation_id, tenant_id=tenant_id, user_id=user_id)
    if not conv:
        raise LookupError("conversation not found")
    return {"conversation": _conversation_result(conv), "imported": imported, "skipped": skipped}


def append_message(
    *, conversation_id: str, tenant_id: str, user_id: str, role: str, content: str,
    citations: list[dict[str, Any]] | None = None, reasoning_internal: str | None = None,
    requested_model_id: str | None = None, actual_model_id: str | None = None, provider_id: str | None = None,
    route_reason: str | None = None, fallback_used: bool = False, execution_mode: str | None = None,
    external_egress: bool | None = None, input_tokens: int | None = None, output_tokens: int | None = None,
    cached_tokens: int | None = None, latency_ms: int | None = None, token_source: str | None = None,
    authorization_scope_hash: str | None = None,
) -> dict[str, Any]:
    if role not in {"system", "user", "assistant", "tool"}:
        raise ValueError("unsupported conversation role")
    readable = _readable_message_content(content)
    safe_content = _stored_message_content(readable, tenant_id=tenant_id, scope_id=conversation_id, role=role)
    safe_mode = execution_mode if execution_mode in _ALLOWED_EXECUTION_MODES else None
    nonneg = lambda v: max(0, int(v)) if v is not None else None
    safe_in, safe_out, safe_cached, safe_lat = nonneg(input_tokens), nonneg(output_tokens), nonneg(cached_tokens), nonneg(latency_ms)
    safe_ts = token_source if token_source in {"provider_reported", "estimated", "local_zero"} else None
    raw_hash = str(authorization_scope_hash or "").strip().lower()
    safe_hash = raw_hash if (role == "assistant" and len(raw_hash) == 64 and all(c in "0123456789abcdef" for c in raw_hash)) else ""
    msg_id, now, token_count, cits_json = f"msg_{uuid.uuid4().hex[:20]}", _now(), max(1, len(readable) // 3), json.dumps(citations or [], ensure_ascii=False)
    reasoning = (reasoning_internal or "")[:10000] or None
    with get_db_connection() as conn:
        if not _get_conversation(conn, conversation_id, tenant_id=tenant_id, user_id=user_id):
            raise LookupError("conversation not found")
        next_seq = int(conn.execute("SELECT COALESCE(MAX(sequence_no), 0) + 1 AS n FROM ai_messages WHERE conversation_id = ?", (conversation_id,)).fetchone()["n"])
        conn.execute("SAVEPOINT ai_message_insert")
        try:
            conn.execute(
                "INSERT INTO ai_messages (id, conversation_id, sequence_no, role, content_safe, reasoning_internal, tool_calls_json, citations_json, token_count, requested_model_id, actual_model_id, provider_id, route_reason, fallback_used, execution_mode, external_egress, input_tokens, output_tokens, cached_tokens, latency_ms, token_source, authorization_scope_hash, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, '[]', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (msg_id, conversation_id, next_seq, role, safe_content, reasoning, cits_json, token_count, requested_model_id, actual_model_id, provider_id, route_reason, int(fallback_used), safe_mode, int(external_egress) if external_egress is not None else None, safe_in, safe_out, safe_cached, safe_lat, safe_ts, safe_hash, now),
            )
        except UndefinedColumn:
            conn.execute("ROLLBACK TO SAVEPOINT ai_message_insert")
            conn.execute("INSERT INTO ai_messages (id, conversation_id, sequence_no, role, content_safe, reasoning_internal, tool_calls_json, citations_json, token_count, created_at) VALUES (?, ?, ?, ?, ?, ?, '[]', ?, ?, ?)", (msg_id, conversation_id, next_seq, role, safe_content, reasoning, cits_json, token_count, now))
        conn.execute("RELEASE SAVEPOINT ai_message_insert")
        conn.execute("UPDATE ai_conversations SET updated_at = ? WHERE id = ?", (now, conversation_id))
        conn.commit()
    return {"id": msg_id, "conversation_id": conversation_id, "sequence_no": next_seq, "role": role, "content": readable, "citations": citations or [], "token_count": token_count, "execution_mode": safe_mode, "external_egress": external_egress, "input_tokens": safe_in, "output_tokens": safe_out, "cached_tokens": safe_cached, "latency_ms": safe_lat, "token_source": safe_ts, "created_at": now}


def get_context(*, conversation_id: str, tenant_id: str, user_id: str, max_messages: int = 40, authorization_scope_hash: str | None = None, hide_out_of_scope_assistant: bool = False) -> dict[str, Any]:
    max_messages = max(1, min(int(max_messages), 100))
    with get_db_connection() as conn:
        conv = _get_conversation(conn, conversation_id, tenant_id=tenant_id, user_id=user_id)
        if not conv:
            raise LookupError("conversation not found")
        conn.execute("SAVEPOINT ai_message_read")
        try:
            rows = conn.execute("SELECT id, sequence_no, role, content_safe, citations_json, token_count, requested_model_id, actual_model_id, provider_id, route_reason, fallback_used, execution_mode, external_egress, input_tokens, output_tokens, cached_tokens, latency_ms, token_source, authorization_scope_hash, created_at FROM ai_messages WHERE conversation_id = ? ORDER BY sequence_no DESC LIMIT ?", (conversation_id, max_messages)).fetchall()
        except UndefinedColumn:
            conn.execute("ROLLBACK TO SAVEPOINT ai_message_read")
            rows = conn.execute("SELECT id, sequence_no, role, content_safe, citations_json, token_count, created_at FROM ai_messages WHERE conversation_id = ? ORDER BY sequence_no DESC LIMIT ?", (conversation_id, max_messages)).fetchall()
        conn.execute("RELEASE SAVEPOINT ai_message_read")
    items = []
    for row in reversed(rows):
        item = dict(row)
        msg_hash = str(item.pop("authorization_scope_hash", "") or "")
        if hide_out_of_scope_assistant and item.get("role") == "assistant" and msg_hash != str(authorization_scope_hash or ""):
            continue
        try:
            item["citations"] = json.loads(item.pop("citations_json") or "[]")
        except Exception:
            item["citations"] = []
        item["content"] = _read_message_content(item.pop("content_safe"), tenant_id=tenant_id, conversation_id=conversation_id)
        if "external_egress" in item:
            item["external_egress"] = None if item["external_egress"] is None else bool(item["external_egress"])
        items.append(item)
    return {"conversation": _conversation_result(conv), "messages": items}


def create_task(*, tenant_id: str, user_id: str, scene: str, conversation_id: str | None = None, max_steps: int = 8, max_tool_calls: int = 12, timeout_seconds: int = 300) -> dict[str, Any]:
    task_id, now = f"aitask_{uuid.uuid4().hex[:20]}", datetime.now(timezone.utc)
    now_iso, bounded_steps, bounded_tools = now.replace(microsecond=0).isoformat(), max(1, min(int(max_steps), 100)), max(1, min(int(max_tool_calls), 200))
    deadline, owner, safe_scene = (now + timedelta(seconds=max(1, min(int(timeout_seconds), 86400)))).isoformat(), _owner(user_id, tenant_id, task_id), str(scene)[:80]
    with get_db_connection() as conn:
        if conversation_id and not _get_conversation(conn, conversation_id, tenant_id=tenant_id, user_id=user_id):
            raise LookupError("conversation not found")
        try:
            conn.execute("INSERT INTO ai_tasks (id, conversation_id, tenant_id, user_id_opaque, scene, state, max_steps, max_tool_calls, deadline_at, cancel_requested, current_steps, current_tool_calls, version, updated_at, created_at) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, 0, 0, 0, 0, ?, ?)", (task_id, conversation_id, tenant_id, owner, safe_scene, bounded_steps, bounded_tools, deadline, now_iso, now_iso))
        except Exception:
            conn.rollback()
            conn.execute("INSERT INTO ai_tasks (id, conversation_id, tenant_id, user_id_opaque, scene, state, max_steps, max_tool_calls, deadline_at, created_at) VALUES (?, ?, ?, ?, ?, 'queued', ?, ?, ?, ?)", (task_id, conversation_id, tenant_id, owner, safe_scene, bounded_steps, bounded_tools, deadline, now_iso))
        conn.commit()
    return {"id": task_id, "state": "queued", "scene": safe_scene, "max_steps": bounded_steps, "max_tool_calls": bounded_tools, "deadline_at": deadline, "created_at": now_iso}


def get_task(*, task_id: str, tenant_id: str, user_id: str) -> dict[str, Any] | None:
    opaque = _owner(user_id, tenant_id, task_id)
    with get_db_connection() as conn:
        try:
            row = conn.execute("SELECT id, conversation_id, scene, state, max_steps, max_tool_calls, current_steps, current_tool_calls, deadline_at, cancel_requested, started_at, finished_at, error_code, version, updated_at, cancel_requested_at, created_at FROM ai_tasks WHERE id = ? AND tenant_id = ? AND user_id_opaque = ?", (task_id, tenant_id, opaque)).fetchone()
        except Exception:
            conn.rollback()
            row = conn.execute("SELECT id, conversation_id, scene, state, max_steps, max_tool_calls, deadline_at, cancel_requested, started_at, finished_at, error_code, created_at FROM ai_tasks WHERE id = ? AND tenant_id = ? AND user_id_opaque = ?", (task_id, tenant_id, opaque)).fetchone()
    return dict(row) if row else None


def request_cancel(*, task_id: str, tenant_id: str, user_id: str) -> bool:
    opaque, now = _owner(user_id, tenant_id, task_id), _now()
    with get_db_connection() as conn:
        try:
            result = conn.execute("UPDATE ai_tasks SET cancel_requested = 1, cancel_requested_at = COALESCE(cancel_requested_at, ?), state = CASE WHEN state IN ('queued', 'running') THEN 'cancelling' ELSE state END, updated_at = ?, version = COALESCE(version, 0) + 1 WHERE id = ? AND tenant_id = ? AND user_id_opaque = ? AND state IN ('queued', 'running', 'cancelling')", (now, now, task_id, tenant_id, opaque))
        except Exception:
            conn.rollback()
            result = conn.execute("UPDATE ai_tasks SET cancel_requested = 1, state = CASE WHEN state IN ('queued', 'running') THEN 'cancelling' ELSE state END WHERE id = ? AND tenant_id = ? AND user_id_opaque = ? AND state IN ('queued', 'running', 'cancelling')", (task_id, tenant_id, opaque))
        conn.commit()
        return bool(result.rowcount)


_TERMINALIZE_TASK_SQL = (
    "UPDATE ai_tasks SET state = CASE WHEN COALESCE(cancel_requested, 0) = 1 THEN 'cancelled' ELSE 'timeout' END, "
    "finished_at = COALESCE(finished_at, ?), error_code = CASE WHEN COALESCE(cancel_requested, 0) = 1 THEN 'TASK_CANCELLED' ELSE 'TASK_TIMEOUT' END, "
    "updated_at = ?, version = COALESCE(version, 0) + 1 WHERE id = ? AND tenant_id = ? AND user_id_opaque = ? "
    "AND state IN ({states}) AND (COALESCE(cancel_requested, 0) = 1 OR (deadline_at IS NOT NULL AND deadline_at <= ?))"
)


def claim_task(*, task_id: str, tenant_id: str, user_id: str) -> dict[str, Any] | None:
    """Atomically claim one queued task and return a private execution token."""
    opaque, now, token = _owner(user_id, tenant_id, task_id), _now(), f"exec_{uuid.uuid4().hex}"
    with get_db_connection() as conn:
        result = _task_exec(conn, "UPDATE ai_tasks SET state = 'running', started_at = COALESCE(started_at, ?), execution_token = ?, updated_at = ?, version = COALESCE(version, 0) + 1 WHERE id = ? AND tenant_id = ? AND user_id_opaque = ? AND state = 'queued' AND COALESCE(cancel_requested, 0) = 0 AND (deadline_at IS NULL OR deadline_at > ?)", (now, token, now, task_id, tenant_id, opaque, now))
        if not result.rowcount:
            conn.execute(_TERMINALIZE_TASK_SQL.format(states="'queued', 'cancelling'"), (now, now, task_id, tenant_id, opaque, now))
            conn.commit()
            return None
        conn.commit()
    return {"task_id": task_id, "execution_token": token, "state": "running", "started_at": now}


def reconcile_task(*, task_id: str, tenant_id: str, user_id: str) -> dict[str, Any] | None:
    """Apply cancellation/timeout terminal state with one atomic update."""
    opaque, now = _owner(user_id, tenant_id, task_id), _now()
    with get_db_connection() as conn:
        _task_exec(conn, _TERMINALIZE_TASK_SQL.format(states="'queued', 'running', 'cancelling'"), (now, now, task_id, tenant_id, opaque, now))
        conn.commit()
    return get_task(task_id=task_id, tenant_id=tenant_id, user_id=user_id)


def _consume_budget(*, task_id: str, tenant_id: str, user_id: str, execution_token: str, counter: str, limit_column: str, terminal_state: str, error_code: str) -> dict[str, Any] | None:
    if counter not in {"current_steps", "current_tool_calls"} or limit_column not in {"max_steps", "max_tool_calls"}:
        raise ValueError("unsupported task budget counter")
    opaque, now = _owner(user_id, tenant_id, task_id), _now()
    with get_db_connection() as conn:
        result = _task_exec(
            conn,
            f"UPDATE ai_tasks SET {counter} = COALESCE({counter}, 0) + 1, state = CASE WHEN COALESCE({counter}, 0) + 1 >= {limit_column} THEN ? ELSE state END, finished_at = CASE WHEN COALESCE({counter}, 0) + 1 >= {limit_column} THEN COALESCE(finished_at, ?) ELSE finished_at END, error_code = CASE WHEN COALESCE({counter}, 0) + 1 >= {limit_column} THEN ? ELSE error_code END, updated_at = ?, version = COALESCE(version, 0) + 1 WHERE id = ? AND tenant_id = ? AND user_id_opaque = ? AND state = 'running' AND execution_token = ? AND COALESCE(cancel_requested, 0) = 0 AND (deadline_at IS NULL OR deadline_at > ?) AND COALESCE({counter}, 0) < {limit_column}",
            (terminal_state, now, error_code, now, task_id, tenant_id, opaque, execution_token, now),
        )
        conn.commit()
    return get_task(task_id=task_id, tenant_id=tenant_id, user_id=user_id) if result.rowcount else reconcile_task(task_id=task_id, tenant_id=tenant_id, user_id=user_id)


def consume_task_step(*, task_id: str, tenant_id: str, user_id: str, execution_token: str) -> dict[str, Any] | None:
    return _consume_budget(task_id=task_id, tenant_id=tenant_id, user_id=user_id, execution_token=execution_token, counter="current_steps", limit_column="max_steps", terminal_state="step_limit", error_code="TASK_STEP_LIMIT")


def consume_task_tool_call(*, task_id: str, tenant_id: str, user_id: str, execution_token: str) -> dict[str, Any] | None:
    return _consume_budget(task_id=task_id, tenant_id=tenant_id, user_id=user_id, execution_token=execution_token, counter="current_tool_calls", limit_column="max_tool_calls", terminal_state="budget_exceeded", error_code="TASK_TOOL_LIMIT")


def complete_task(*, task_id: str, tenant_id: str, user_id: str, execution_token: str, result: str = "") -> bool:
    del result
    opaque, now = _owner(user_id, tenant_id, task_id), _now()
    with get_db_connection() as conn:
        update = _task_exec(conn, "UPDATE ai_tasks SET state = 'completed', finished_at = ?, error_code = NULL, updated_at = ?, version = COALESCE(version, 0) + 1 WHERE id = ? AND tenant_id = ? AND user_id_opaque = ? AND state = 'running' AND execution_token = ? AND COALESCE(cancel_requested, 0) = 0 AND (deadline_at IS NULL OR deadline_at > ?)", (now, now, task_id, tenant_id, opaque, execution_token, now))
        conn.commit()
    return bool(update.rowcount)


def fail_task(*, task_id: str, tenant_id: str, user_id: str, execution_token: str, error_code: str = "TASK_FAILED") -> bool:
    opaque, now = _owner(user_id, tenant_id, task_id), _now()
    with get_db_connection() as conn:
        update = _task_exec(conn, "UPDATE ai_tasks SET state = 'failed', finished_at = ?, error_code = ?, updated_at = ?, version = COALESCE(version, 0) + 1 WHERE id = ? AND tenant_id = ? AND user_id_opaque = ? AND state = 'running' AND COALESCE(cancel_requested, 0) = 0 AND execution_token = ?", (now, str(error_code or "TASK_FAILED")[:120], now, task_id, tenant_id, opaque, execution_token))
        conn.commit()
    return bool(update.rowcount)
