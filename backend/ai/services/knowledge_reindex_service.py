"""Metadata Reindex service for the RAG Pipeline v2.

Document-scoped and transactional: old chunks are replaced only after parsing,
validation, and all embeddings for the new chunk set succeed.
"""
from __future__ import annotations
import hashlib, json, logging, threading, uuid
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional
from database.core import _USE_PG, execute_values_batch, get_db_connection
from core.tenant_policy import tenant_id_for_write
from ai.chunking.engine import ChunkingEngine
from ai.providers.embedding import (
    EmbeddingProviderError, assert_pgvector_column_compatible, embed_documents_batch,
    embedding_contract, embedding_metadata, embedding_provider,
)
from ai.services import semantic_vectors
from ai.security.gateway import SecurityBlocked
from ai.services.knowledge_metadata import (
    MetadataParseError, MetadataValidationError, chunk_projection_metadata,
    json_safe_metadata, merge_metadata, metadata_columns, validate_metadata,
)
from ai.services.knowledge_source_parser import KnowledgeSourceParseError, parse_knowledge_source
from ai.services.retrieval_contract import retrieval_cache
from ai.services.metrics import ai_metrics

logger = logging.getLogger(__name__)
DEFAULT_BATCH_SIZE, MIN_BATCH_SIZE, MAX_BATCH_SIZE = 250, 1, 5000
DEFAULT_LEASE_SECONDS = 15 * 60
_CONTROL_KEY = "_db022_control"
_SUPPORTED_OPERATIONS = frozenset({"reparse", "rechunk", "reindex"})
_JOB_UPDATE_FIELDS = frozenset({
    "scope_json", "status", "total", "parsed", "failed", "updated", "rechunked",
    "embedding_success", "embedding_failed", "error_log_json", "started_at", "finished_at", "updated_at",
})
_COUNTER_KEYS = ("parsed", "updated", "rechunked", "embedding_success", "embedding_failed")


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class ReindexLeaseLost(RuntimeError):
    """Raised when a worker no longer owns the database lease."""


class ReindexDocumentChanged(RuntimeError):
    """Raised when a document changes while its derived rows are rebuilding."""
    code = "KNOWLEDGE_DOCUMENT_CHANGED_DURING_REBUILD"


def _clamp_batch_size(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = DEFAULT_BATCH_SIZE
    return max(MIN_BATCH_SIZE, min(MAX_BATCH_SIZE, parsed))


class _ReindexLease:
    """Database-backed expiring fence lease using ``scheduler_locks``."""
    def __init__(self, job_id: str, *, lease_seconds: int = DEFAULT_LEASE_SECONDS):
        self.lock_name = f"knowledge_reindex:{job_id}"
        self.owner_token = f"reindex-worker:{uuid.uuid4().hex}"
        self.lease_seconds = max(30, int(lease_seconds))
        self._held = False

    def _run(self, label: str, fn: Any, fail_event: Optional[str] = None) -> bool:
        with get_db_connection() as conn:
            try:
                ok = bool(fn(conn))
                conn.commit()
                return ok
            except Exception:
                try:
                    conn.rollback()
                except Exception as exc:
                    logger.debug("Rollback after reindex lease %s failed code=AI_REINDEX_LEASE_ROLLBACK_FAILED error=%s", label, type(exc).__name__)
                if fail_event:
                    ai_metrics.job_event("reindex", fail_event)
                return False

    def acquire(self) -> bool:
        now = datetime.now(timezone.utc).replace(microsecond=0)
        expires = now + timedelta(seconds=self.lease_seconds)

        def _op(conn: Any) -> bool:
            conn.execute("DELETE FROM scheduler_locks WHERE expires_at <= ?", (now,))
            row = conn.execute(
                "INSERT INTO scheduler_locks (lock_name, owner_token, locked_at, expires_at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (lock_name) DO UPDATE SET owner_token = EXCLUDED.owner_token, locked_at = EXCLUDED.locked_at, expires_at = EXCLUDED.expires_at "
                "WHERE scheduler_locks.expires_at <= EXCLUDED.locked_at RETURNING lock_name",
                (self.lock_name, self.owner_token, now, expires),
            )
            return row.fetchone() is not None

        if not self._run("acquire", _op):
            ai_metrics.job_event("reindex", "lease_held")
            return False
        ai_metrics.job_event("reindex", "lease_acquired")
        self._held = True
        return True

    def heartbeat(self) -> bool:
        if not self._held:
            return False
        now = datetime.now(timezone.utc).replace(microsecond=0)
        expires = now + timedelta(seconds=self.lease_seconds)

        def _op(conn: Any) -> bool:
            cur = conn.execute("UPDATE scheduler_locks SET expires_at = ? WHERE lock_name = ? AND owner_token = ? AND expires_at >= ?", (expires, self.lock_name, self.owner_token, now))
            return int(getattr(cur, "rowcount", 0) or 0) == 1

        if not self._run("renew", _op):
            self._held = False
            ai_metrics.job_event("reindex", "lease_lost")
            return False
        return True

    def release(self) -> None:
        if not self._held:
            return
        try:
            self._run("release", lambda conn: conn.execute("DELETE FROM scheduler_locks WHERE lock_name = ? AND owner_token = ?", (self.lock_name, self.owner_token)))
        finally:
            self._held = False


class KnowledgeReindexService:
    def _ensure_job_table(self, cursor) -> None:
        cursor.execute(
            "CREATE TABLE IF NOT EXISTS ai_knowledge_reindex_job ("
            "id TEXT PRIMARY KEY, tenant_id TEXT NOT NULL DEFAULT 'tenant-default', scope_json TEXT NOT NULL DEFAULT '{}', "
            "dry_run INTEGER NOT NULL DEFAULT 0, status TEXT NOT NULL DEFAULT 'queued', total INTEGER NOT NULL DEFAULT 0, "
            "parsed INTEGER NOT NULL DEFAULT 0, failed INTEGER NOT NULL DEFAULT 0, updated INTEGER NOT NULL DEFAULT 0, "
            "rechunked INTEGER NOT NULL DEFAULT 0, embedding_success INTEGER NOT NULL DEFAULT 0, embedding_failed INTEGER NOT NULL DEFAULT 0, "
            "error_log_json TEXT NOT NULL DEFAULT '[]', operation TEXT NOT NULL DEFAULT 'reindex', action_id TEXT, "
            "created_at TEXT NOT NULL, started_at TEXT, finished_at TEXT, updated_at TEXT NOT NULL)"
        )
        # m0145 adds these columns on existing installations; check first so PG transactions never abort.
        existing = self._table_columns(cursor, "ai_knowledge_reindex_job")
        if "operation" not in existing:
            cursor.execute("ALTER TABLE ai_knowledge_reindex_job ADD COLUMN operation TEXT NOT NULL DEFAULT 'reindex'")
        if "action_id" not in existing:
            cursor.execute("ALTER TABLE ai_knowledge_reindex_job ADD COLUMN action_id TEXT")

    @staticmethod
    def _external_scope(scope: Dict[str, Any] | None) -> dict[str, Any]:
        value = dict(scope or {})
        value.pop(_CONTROL_KEY, None)
        return value

    @staticmethod
    def _stored_scope(scope: Dict[str, Any], *, batch_size: int, cursor: str | None = None) -> dict[str, Any]:
        value = KnowledgeReindexService._external_scope(scope)
        value[_CONTROL_KEY] = {"batch_size": _clamp_batch_size(batch_size), "cursor": str(cursor) if cursor else None}
        return value

    @staticmethod
    def _decode_scope(raw_scope: Any) -> tuple[dict[str, Any], dict[str, Any]]:
        try:
            value = json.loads(raw_scope or "{}")
        except (TypeError, ValueError):
            value = {}
        value = value if isinstance(value, dict) else {}
        control = value.get(_CONTROL_KEY)
        return KnowledgeReindexService._external_scope(value), (control if isinstance(control, dict) else {})

    @staticmethod
    def _table_columns(cursor, table: str) -> set[str]:
        cursor.execute(f"SELECT * FROM {table} WHERE 1 = 0")
        return {str(d[0]) for d in (cursor.description or [])}

    def _scope_clause(self, cursor, scope: Dict[str, Any], tenant_id: str) -> tuple[str, list[Any]]:
        del tenant_id
        columns = self._table_columns(cursor, "ai_document")
        where, params = ["d.status = 'active'"], []
        if scope.get("document_id"):
            where.append("d.id = ?")
            params.append(str(scope["document_id"]))
        if scope.get("vendor") and "vendor" in columns:
            where.append("LOWER(d.vendor) = LOWER(?)")
            params.append(str(scope["vendor"]))
        if scope.get("directory_path") and "metadata_json" in columns:
            where.append("LOWER(COALESCE(CAST(d.metadata_json AS TEXT), '')) LIKE ?")
            params.append("%" + str(scope["directory_path"]).strip("/").lower() + "%")
        return " AND ".join(where), params

    def _count_documents(self, scope: Dict[str, Any], tenant_id: str) -> int:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            where, params = self._scope_clause(cursor, scope, tenant_id)
            row = cursor.execute(f"SELECT COUNT(*) FROM ai_document d WHERE {where}", params).fetchone()
            return int(row[0] or 0) if row else 0

    def _select_document_batch(self, scope: Dict[str, Any], tenant_id: str, *, after_id: str | None, batch_size: int) -> list[dict[str, Any]]:
        """Fetch a stable keyset page without loading the full corpus."""
        with get_db_connection() as conn:
            cursor = conn.cursor()
            where, params = self._scope_clause(cursor, scope, tenant_id)
            if after_id:
                where += " AND d.id > ?"
                params.append(str(after_id))
            cursor.execute(f"SELECT * FROM ai_document d WHERE {where} ORDER BY d.id LIMIT ?", [*params, _clamp_batch_size(batch_size)])
            cols = [str(item[0]) for item in (cursor.description or [])]
            return [dict(zip(cols, row)) for row in cursor.fetchall()]

    @staticmethod
    def _json_value(value: Dict[str, Any]) -> Any:
        if _USE_PG:
            try:
                from psycopg2.extras import Json
                return Json(value, dumps=lambda item: json.dumps(item, ensure_ascii=False))
            except ImportError:
                pass
        return json_safe_metadata(value)

    def _update_job(self, job_id: str, **values: Any) -> None:
        if not values:
            return
        if (unknown := set(values) - _JOB_UPDATE_FIELDS):
            raise ValueError(f"Unsupported reindex job update field(s): {sorted(unknown)}")
        values["updated_at"] = _now()
        with get_db_connection() as conn:
            cursor = conn.cursor()
            self._ensure_job_table(cursor)
            cursor.execute(f"UPDATE ai_knowledge_reindex_job SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", [*values.values(), job_id])
            conn.commit()

    def create_job(
        self, *, tenant_id: str = "tenant-default", scope: Optional[Dict[str, Any]] = None,
        dry_run: bool = False, run_async: bool = True, batch_size: int = DEFAULT_BATCH_SIZE,
        operation: str = "reindex", action_id: str | None = None,
    ) -> Dict[str, Any]:
        operation = str(operation or "reindex").strip().lower()
        if operation not in _SUPPORTED_OPERATIONS:
            raise ValueError("Unsupported knowledge document operation")
        scope, safe_batch, job_id, now = self._external_scope(scope), _clamp_batch_size(batch_size), f"reindex_{uuid.uuid4().hex[:16]}", _now()
        if scope.get("document_id"):
            with get_db_connection() as conn:
                row = conn.execute("SELECT tenant_id FROM ai_document WHERE id = ?", (str(scope["document_id"]),)).fetchone()
            tenant_id = str((row[0] if row else None) or tenant_id_for_write(requested=tenant_id))
        else:
            tenant_id = tenant_id_for_write(requested=tenant_id)
        total = self._count_documents(scope, tenant_id)
        with get_db_connection() as conn:
            cursor = conn.cursor()
            self._ensure_job_table(cursor)
            cursor.execute(
                "INSERT INTO ai_knowledge_reindex_job (id, tenant_id, scope_json, dry_run, status, total, operation, action_id, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, 'queued', ?, ?, ?, ?, ?)",
                (job_id, tenant_id, json.dumps(self._stored_scope(scope, batch_size=safe_batch), ensure_ascii=False), 1 if dry_run else 0, total, operation, action_id, now, now),
            )
            conn.commit()
        ai_metrics.job_event("reindex", "enqueued")
        if run_async:
            threading.Thread(target=self.run_job, args=(job_id,), daemon=True, name=f"rag-reindex-{job_id}").start()
        else:
            self.run_job(job_id)
        return self.get_status(job_id) or {"id": job_id, "status": "queued", "total": total, "batch_size": safe_batch, "operation": operation, "action_id": action_id}

    def _record_failure(self, job_id: str, document: dict[str, Any], error: str) -> None:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            self._ensure_job_table(cursor)
            row = cursor.execute("SELECT error_log_json, failed FROM ai_knowledge_reindex_job WHERE id = ?", (job_id,)).fetchone() or ("[]", 0)
            try:
                errors = json.loads(row[0] or "[]")
            except (TypeError, ValueError):
                errors = []
            errors.append({"document_id": document.get("id"), "name": document.get("name"), "error": error})
            cursor.execute("UPDATE ai_knowledge_reindex_job SET failed = ?, error_log_json = ?, updated_at = ? WHERE id = ?", (int(row[1] or 0) + 1, json.dumps(errors, ensure_ascii=False), _now(), job_id))
            conn.commit()
        ai_metrics.job_event("reindex", "document_failed")

    def _mark_document_parse_error(self, document: dict[str, Any], error: str) -> None:
        if "metadata_parse_status" not in document:
            return
        with get_db_connection() as conn:
            conn.execute("UPDATE ai_document SET metadata_parse_status = ?, metadata_parse_error = ?, ingestion_status = ? WHERE id = ?", ("failed", error[:2000], "failed", document["id"]))
            conn.commit()

    def _sync_action_status(self, job: dict[str, Any], status: str, *, error_code: str | None = None) -> None:
        action_id = str(job.get("action_id") or "").strip()
        if not action_id:
            return
        try:
            with get_db_connection() as conn:
                conn.execute("UPDATE ai_knowledge_document_action SET status = ?, error_code = ?, completed_at = ? WHERE id = ?", (status, error_code, _now(), action_id))
                conn.commit()
        except Exception:
            return

    @staticmethod
    def _prepare_document(document: dict[str, Any], *, metadata_source: str, content_override: str = "") -> tuple[Any, dict[str, Any], str, str, str, Optional[str]]:
        try:
            parsed = parse_knowledge_source(metadata_source, filename=str(document.get("name") or ""))
        except KnowledgeSourceParseError as exc:
            raise ValueError(f"知识文档文件格式无法解析: {exc.message}") from exc
        raw_meta = document.get("metadata_json")
        if isinstance(raw_meta, dict):
            source_meta = raw_meta
        elif raw_meta:
            try:
                loaded = json.loads(str(raw_meta))
                source_meta = loaded if isinstance(loaded, dict) else {}
            except (TypeError, ValueError):
                source_meta = {}
        else:
            source_meta = {}
        dir_path = source_meta.get("knowledge_directory_path") or source_meta.get("source_relative_path")
        validated = validate_metadata(parsed.metadata, directory_path=dir_path, name=document.get("name"), allow_missing_required=parsed.metadata_parse_status == "missing")
        merged = merge_metadata(validated, source_meta)
        merged.setdefault("document_id", document.get("document_id") or document.get("id"))
        merged.setdefault("status", document.get("status") or "active")
        merged.setdefault("exclude_from_rag", False)
        content = content_override or parsed.content.strip()
        content_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
        merged.setdefault("document_version", str(merged.get("source_version") or content_hash[:16]))
        merged.setdefault("parser_version", ChunkingEngine.parser_version)
        merged.setdefault("index_version", document.get("index_version") or ChunkingEngine.default_index_version)
        platform = merged.get("cli_platform")
        platform = None if str(platform or "").lower() == "all" else platform
        vendor = merged.get("vendor") or document.get("vendor") or "all"
        return parsed, merged, content, content_hash, vendor, platform

    def _base_doc_values(self, document: dict[str, Any], parsed: Any, merged: dict[str, Any], content: str, content_hash: str, vendor: str, platform: Optional[str], ingestion_status: str, now: str) -> dict[str, Any]:
        return {
            "vendor": vendor, "platform": platform, "metadata_json": self._json_value(merged),
            "normalized_content": content, "fts_text": f"{document.get('name') or ''}\n{content}",
            "content_hash": content_hash, "ingestion_status": ingestion_status,
            "metadata_parse_status": parsed.metadata_parse_status, "metadata_parse_error": parsed.metadata_parse_error,
            "parser_version": merged.get("parser_version"), "document_version": merged.get("document_version"),
            "index_version": merged.get("index_version"), "updated_at": now,
            "exclude_from_rag": 1 if merged.get("exclude_from_rag") else 0, **metadata_columns(merged),
        }

    def _process_document(self, document: dict[str, Any], dry_run: bool, operation: str = "reindex") -> dict[str, int]:
        """Reparse is metadata-only; rechunk/reindex atomically rebuild chunks."""
        op = str(operation or "reindex").strip().lower()
        if op not in _SUPPORTED_OPERATIONS:
            raise ValueError("Unsupported knowledge document operation")
        return self._process_reparse(document, dry_run) if op == "reparse" else self._process_full_reindex(document, dry_run)

    def _process_reparse(self, document: dict[str, Any], dry_run: bool) -> dict[str, int]:
        raw = str(document.get("original_content") or document.get("normalized_content") or "")
        parsed, merged, content, content_hash, vendor, platform = self._prepare_document(document, metadata_source=raw)
        if dry_run:
            return {"parsed": 1, "updated": 0, "rechunked": 0, "embedding_success": 0, "embedding_failed": 0}
        status = "ready" if str(document.get("normalized_content") or "").strip() == content else "rechunk_required"
        values = {**self._base_doc_values(document, parsed, merged, content, content_hash, vendor, platform, status, _now()), "original_content": parsed.original_content}
        with get_db_connection() as conn:
            cursor = conn.cursor()
            avail = self._table_columns(cursor, "ai_document")
            values = {k: v for k, v in values.items() if k in avail}
            cursor.execute(f"UPDATE ai_document SET {', '.join(f'{k} = ?' for k in values)} WHERE id = ?", [*values.values(), document["id"]])
            conn.commit()
        retrieval_cache.invalidate_documents([document["id"]])
        return {"parsed": 1, "updated": 1, "rechunked": 0, "embedding_success": 0, "embedding_failed": 0}

    def _process_full_reindex(self, document: dict[str, Any], dry_run: bool) -> dict[str, int]:
        original = str(document.get("original_content") or "")
        normalized = str(document.get("normalized_content") or "").strip()
        parsed, merged, content, content_hash, vendor, platform = self._prepare_document(document, metadata_source=original or normalized, content_override=normalized)
        chunks = ChunkingEngine().chunk(content, document_identity=str(document["id"]), document_metadata={**merged, "vendor": vendor, "platform": platform}, target_tokens_override=800)
        tenant_id = str(document.get("tenant_id") or "tenant-default")
        vectors = embed_documents_batch([c.embedding_content for c in chunks], provider=embedding_provider, tenant_id=tenant_id, task_id=f"knowledge-reindex:{document['id']}", idempotency_namespace=f"knowledge:{tenant_id}")
        contract, emb_info = embedding_contract(embedding_provider), embedding_metadata()
        counters = {"parsed": 1, "updated": 0, "rechunked": len(chunks), "embedding_success": len(vectors), "embedding_failed": 0}
        if dry_run:
            return counters
        sem_batch = semantic_vectors.embed_chunks([c.embedding_content for c in chunks], tenant_id=tenant_id, task_id=f"knowledge-reindex-semantic:{document['id']}")
        if sem_batch.status == "ok":
            counters["semantic_embedding_success"] = len(sem_batch.vectors)
        elif sem_batch.status == "failed":
            counters["semantic_embedding_failed"] = len(chunks)
        now = _now()
        values = {
            **self._base_doc_values(document, parsed, merged, content, content_hash, vendor, platform, "ready", now),
            "chunking_version": "v2", "chunker_version": ChunkingEngine.chunker_version,
            "embedding_mode": contract.mode, "embedding_contract_version": contract.contract_version,
            "embedding_model": emb_info.get("embedding_model"), "embedding_dimensions": emb_info.get("embedding_dimensions"),
            "embedding_version": emb_info.get("embedding_version"),
        }
        with get_db_connection() as conn:
            cursor = conn.cursor()
            avail_docs = self._table_columns(cursor, "ai_document")
            values = {k: v for k, v in values.items() if k in avail_docs}
            preds, p_params = ["id = ?"], [document["id"]]
            if "tenant_id" in avail_docs:
                preds.append("COALESCE(tenant_id, 'tenant-default') = ?")
                p_params.append(tenant_id)
            expected_upd = str(document.get("_reindex_expected_updated_at") or "").strip()
            if expected_upd and "updated_at" in avail_docs:
                preds.append("updated_at = ?")
                p_params.append(expected_upd)
            cursor.execute(f"UPDATE ai_document SET {', '.join(f'{k} = ?' for k in values)} WHERE {' AND '.join(preds)}", [*values.values(), *p_params])
            if expected_upd and int(getattr(cursor, "rowcount", 0) or 0) != 1:
                raise ReindexDocumentChanged()
            cursor.execute("DELETE FROM ai_document_chunk WHERE document_id = ?", (document["id"],))
            avail_chunks = self._table_columns(cursor, "ai_document_chunk")
            assert_pgvector_column_compatible(cursor, expected_dimensions=contract.dimensions)
            if sem_batch.status == "ok":
                sem_batch = semantic_vectors.guard_column(cursor, sem_batch)
            shared_meta = {k: v for k, v in metadata_columns(merged).items() if k != "document_id" and k in avail_chunks}
            col_order: list[str] | None = None
            chunk_rows: list[tuple[Any, ...]] = []
            for idx, (chunk, vector) in enumerate(zip(chunks, vectors)):
                section = chunk.to_dict()["section"]
                c_meta = chunk_projection_metadata({**merged, **chunk.metadata, "chunk_index": idx, "chunk_idx": idx, "section": section})
                c_vals = {
                    "id": chunk.chunk_id, "document_id": document["id"], "content": chunk.raw_content, "raw_content": chunk.raw_content,
                    "embedding_content": chunk.embedding_content, "embedding": json.dumps(vector), "embedding_vector": json.dumps(vector, separators=(",", ":")),
                    "search_text": f"{section}\n{chunk.embedding_content}", "retrieval_index_version": "retrieval-v1",
                    "metadata_json": self._json_value(c_meta), "page": int(chunk.page or chunk.source_locator.get("line_start") or idx + 1),
                    "section": section, "created_at": now, "parent_chunk_id": chunk.parent_chunk_id, "chunk_role": chunk.chunk_role,
                    "chunk_type": chunk.chunk_type, "ordinal": chunk.ordinal, "heading_path_json": json.dumps(list(chunk.heading_path), ensure_ascii=False),
                    "token_count": chunk.token_count, "content_hash": chunk.content_hash, "source_locator_json": json.dumps(chunk.source_locator, ensure_ascii=False),
                    "chunking_version": "v2", "is_retrieval_candidate": 1 if chunk.is_retrieval_candidate else 0, "oversize_reason": chunk.oversize_reason,
                    "chunker_version": ChunkingEngine.chunker_version, "structure_types_json": json.dumps(list(chunk.structure_types), ensure_ascii=False),
                    "neighbor_chunk_ids_json": json.dumps(list(chunk.neighbor_chunk_ids), ensure_ascii=False), "parser_version": chunk.parser_version,
                    "document_version": chunk.document_version, "index_version": chunk.index_version, "embedding_mode": contract.mode,
                    "embedding_contract_version": contract.contract_version, "chunk_index": idx, "embedding_model": emb_info.get("embedding_model"),
                    "embedding_dimensions": len(vector), "embedding_version": emb_info.get("embedding_version"),
                    **shared_meta, **sem_batch.columns_for(idx, chunk.embedding_content, now=now),
                }
                if col_order is None:
                    col_order = [k for k in c_vals if k in avail_chunks]
                chunk_rows.append(tuple(c_vals.get(k) for k in col_order))
            if chunk_rows and col_order:
                execute_values_batch(cursor, f"INSERT INTO ai_document_chunk ({', '.join(col_order)}) VALUES ({', '.join('?' for _ in col_order)})", chunk_rows)
            conn.commit()
        counters["updated"] = 1
        retrieval_cache.invalidate_documents([document["id"]])
        return counters

    def _read_job_record(self, job_id: str) -> Optional[Dict[str, Any]]:
        with get_db_connection() as conn:
            cursor = conn.cursor()
            self._ensure_job_table(cursor)
            row = cursor.execute("SELECT * FROM ai_knowledge_reindex_job WHERE id = ?", (job_id,)).fetchone()
            return dict(zip([str(i[0]) for i in (cursor.description or [])], row)) if row else None

    def run_job(self, job_id: str) -> Dict[str, Any]:
        raw = self._read_job_record(job_id)
        if not raw:
            raise KeyError(job_id)
        if str(raw.get("status") or "").lower() in {"completed", "succeeded", "cancelled"}:
            return self.get_status(job_id) or {}
        scope, control = self._decode_scope(raw.get("scope_json"))
        tenant_id, dry_run = raw.get("tenant_id") or "tenant-default", bool(raw.get("dry_run"))
        operation = str(raw.get("operation") or "reindex").strip().lower()
        if operation not in _SUPPORTED_OPERATIONS:
            self._update_job(job_id, status="failed", error_log_json=json.dumps([{"code": "KNOWLEDGE_OPERATION_INVALID"}], ensure_ascii=False), finished_at=_now())
            self._sync_action_status(raw, "failed", error_code="KNOWLEDGE_OPERATION_INVALID")
            return self.get_status(job_id) or raw
        batch_size, cursor_cp = _clamp_batch_size(control.get("batch_size")), str(control.get("cursor") or "") or None
        lease = _ReindexLease(job_id)
        if not lease.acquire():
            logger.info("[RAG reindex] job=%s lease is held; skipping duplicate worker", job_id)
            return self.get_status(job_id) or raw
        counters = {k: int(raw.get(k) or 0) for k in ("parsed", "failed", "updated", "rechunked", "embedding_success", "embedding_failed")}
        encode_scope = lambda cp=None: json.dumps(self._stored_scope(scope, batch_size=batch_size, cursor=cp), ensure_ascii=False)
        try:
            self._update_job(job_id, status="running", started_at=raw.get("started_at") or _now(), total=self._count_documents(scope, str(tenant_id)), scope_json=encode_scope(cursor_cp))
            while True:
                if not lease.heartbeat():
                    raise ReindexLeaseLost(job_id)
                documents = self._select_document_batch(scope, str(tenant_id), after_id=cursor_cp, batch_size=batch_size)
                if not documents:
                    break
                for document in documents:
                    if not lease.heartbeat():
                        raise ReindexLeaseLost(job_id)
                    try:
                        document = {**document, "_reindex_expected_updated_at": document.get("updated_at")}
                        # Preserve the two-argument seam for V1/DB-022 compatibility tests.
                        result = self._process_document(document, dry_run) if operation == "reindex" else self._process_document(document, dry_run, operation=operation)
                        for key in _COUNTER_KEYS:
                            counters[key] += int(result.get(key) or 0)
                    except (EmbeddingProviderError, SecurityBlocked, MetadataParseError, MetadataValidationError, ValueError) as exc:
                        err = str(exc)
                        self._record_failure(job_id, document, err)
                        self._mark_document_parse_error(document, err)
                        counters["failed"] += 1
                    except Exception as exc:
                        err = f"{type(exc).__name__}: {exc}"
                        self._record_failure(job_id, document, err)
                        counters["failed"] += 1
                        if "embed" in err.lower() or "vector" in err.lower():
                            counters["embedding_failed"] += 1
                cursor_cp = str(documents[-1].get("id") or cursor_cp or "") or None
                self._update_job(job_id, **counters, scope_json=encode_scope(cursor_cp))
            self._update_job(job_id, **counters, status="completed", finished_at=_now(), scope_json=encode_scope())
            ai_metrics.job_event("reindex", "succeeded")
            self._sync_action_status(raw, "failed" if counters["failed"] else "succeeded", error_code="KNOWLEDGE_ACTION_PARTIAL_FAILURE" if counters["failed"] else None)
        except ReindexLeaseLost:
            logger.warning("[RAG reindex] job=%s lease lost; checkpoint retained", job_id)
            ai_metrics.job_event("reindex", "lease_lost")
            try:
                self._update_job(job_id, **counters, status="retry_wait", scope_json=encode_scope(cursor_cp))
            except Exception:
                logger.error("[RAG reindex] job=%s could not persist lease-loss checkpoint", job_id, exc_info=True)
            self._sync_action_status(raw, "failed", error_code="KNOWLEDGE_ACTION_LEASE_LOST")
        except Exception as exc:
            logger.error("[RAG reindex] job=%s failed: %s", job_id, type(exc).__name__, exc_info=True)
            ai_metrics.job_event("reindex", "failed")
            self._update_job(job_id, **counters, status="failed", finished_at=_now(), scope_json=encode_scope(cursor_cp))
            self._sync_action_status(raw, "failed", error_code="KNOWLEDGE_ACTION_JOB_FAILED")
        finally:
            lease.release()
        return self.get_status(job_id) or {}

    def get_status(self, job_id: str) -> Optional[Dict[str, Any]]:
        value = self._read_job_record(job_id)
        if value is None:
            return None
        scope, control = self._decode_scope(value.pop("scope_json", "{}"))
        value.update({"scope": scope, "batch_size": _clamp_batch_size(control.get("batch_size")), "checkpointed": bool(control.get("cursor"))})
        try:
            value["errors"] = json.loads(value.pop("error_log_json") or "[]")
        except (TypeError, ValueError):
            value["errors"] = []
        value["dry_run"] = bool(value.get("dry_run"))
        value["processed"] = int(value.get("parsed") or 0) + int(value.get("failed") or 0)
        total = int(value.get("total") or 0)
        value["progress_percent"] = 100 if total == 0 else round(min(100, value["processed"] * 100 / total), 2)
        return value

    def retry(self, job_id: str, *, run_async: bool = True) -> Dict[str, Any]:
        previous = self.get_status(job_id)
        if not previous:
            raise KeyError(job_id)
        return self.create_job(
            tenant_id=previous.get("tenant_id") or "tenant-default", scope=previous.get("scope") or {},
            dry_run=False, run_async=run_async, batch_size=_clamp_batch_size(previous.get("batch_size")),
            operation=str(previous.get("operation") or "reindex"), action_id=previous.get("action_id"),
        )


knowledge_reindex_service = KnowledgeReindexService()
