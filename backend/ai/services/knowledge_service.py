"""AI Knowledge Base and Document Chunking Service."""
from __future__ import annotations
import hashlib, json, logging, re, uuid
from contextlib import nullcontext
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional
from psycopg2.extras import Json
from core.tenant_policy import tenant_id_for_write
from database.core import execute_values_batch, get_db_connection
from ai.chunking.engine import ChunkingEngine
from ai.providers.embedding import EmbeddingProviderError, assert_pgvector_column_compatible, embed_documents_batch, embedding_contract, embedding_metadata, embedding_provider
from ai.security.gateway import SecurityBlocked
from ai.services import semantic_vectors
from ai.services.knowledge_metadata import (
    DIRECTORY_VENDOR_MAP, MetadataParseError, MetadataValidationError, ROOT_CATEGORY_MAP,
    canonical_vendor, chunk_projection_metadata, directory_metadata_for_document,
    document_category_query_values, json_safe_metadata, merge_metadata, metadata_columns,
    metadata_governance, normalize_facet_value, validate_metadata,
)
from ai.services.knowledge_source_parser import KnowledgeSourceParseError, parse_knowledge_source
from ai.services.rag_policy import document_is_visible, parse_acl
from ai.services.retrieval_contract import retrieval_cache

logger = logging.getLogger(__name__)
_DEFAULT_DIRECTORY_NAMES = ("01_product", "02_commands", "03_configuration", "04_cli_outputs", "05_troubleshooting", "06_examples")
_DEFAULT_VENDOR_DIRECTORY_NAMES = ("huawei", "h3c", "cisco", "ruijie")
_DIRECTORY_CONTROL_CHARS = re.compile(r"[\x00-\x1f\x7f]")
_OFFICIAL_KNOWLEDGE_TYPES = ("official_vendor", "official_url", "official_local", "official_template")
_ENTERPRISE_KNOWLEDGE_TYPES = ("internal_sop", "internal_standard", "case", "user_document", "sample")
_DOCUMENT_ACTIONS = frozenset({"delete", "disable", "enable", "reparse", "rechunk", "reindex"})
_ALLOWED_STATUSES = frozenset({"active", "draft", "published", "quarantined", "superseded", "disabled", "all"})
_ALLOWED_GOV = frozenset({"ready", "pending_review", "approved", "rejected", "all"})
_CHUNK_DETAIL_SENSITIVE_KEY_RE = re.compile(r"(?:secret|password|passwd|token|api[_-]?key|credential|authorization|cookie|private[_-]?key|tenant[_-]?id|user[_-]?id|acl|permission|identity)", re.I)
_CHUNK_DETAIL_MAX_TEXT = 20_000
_DIR_SELECT = "SELECT id, knowledge_base_id, tenant_id, parent_id, name, path, depth, is_system, sort_order, created_by, created_at, updated_at FROM ai_knowledge_directory"
_ACTION_RECOVERY = {
    "disable": "POST /api/ai/assistant/documents/{id}/actions/enable",
    "enable": "POST /api/ai/assistant/documents/{id}/actions/disable",
    "reparse": "rechunk or reindex the same document if body/index becomes stale",
    "rechunk": "reindex the same document if embedding/index repair is required",
    "reindex": "retry the returned reindex job",
    "delete": "restore from the approved PostgreSQL backup; no in-place undelete",
}
_SEMANTIC_FIELDS = (
    "document_id", "document_category", "product_family", "product_series", "product_model", "os_family",
    "os_generation", "software_train", "software_release", "cli_platform", "feature_domain", "feature",
    "subfeature", "risk_level", "verification_level", "rag_priority", "metadata_parse_status",
    "metadata_governance_status", "metadata_governance_reason", "exclude_from_rag",
)
_CHUNK_DETAIL_FIELDS = (
    "id", "page", "section", "content", "created_at", "parent_chunk_id", "chunk_role", "chunk_type", "ordinal",
    "metadata_json", "heading_path_json", "token_count", "content_hash", "source_locator_json", "chunking_version",
    "document_version", "index_version", "parser_version", "neighbor_chunk_ids_json", "is_retrieval_candidate",
)

def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()

def _json_db_value(value: Dict[str, Any]) -> Any:
    return Json(value, dumps=lambda item: json.dumps(item, ensure_ascii=False))

def _legacy_tenant_filter(tenant_id: str | None, *, alias: str = "") -> tuple[str, list[Any]]:
    if tenant_id is None: return "", []
    col = f"{alias}tenant_id"
    return f" AND (COALESCE({col}, 'tenant-default') = ? OR {col} = 'tenant-default')", [tenant_id]

def _directory_filter_sql(directory_path: Optional[str], document_columns: set[str], *, table_alias: str = "d") -> tuple[str, List[Any]]:
    parts = [p.strip().lower() for p in str(directory_path or "").replace("\\", "/").split("/") if p.strip()]
    if parts and parts[0] == "kb_import": parts = parts[1:]
    if not parts: return "1 = 0", []
    norm_path, clauses, params = "/".join(parts), [], []
    has_meta = "metadata_json" in document_columns
    meta_expr = f"LOWER(COALESCE(CAST({table_alias}.metadata_json AS TEXT), ''))"
    if has_meta:
        clauses.append(f"({meta_expr} LIKE ? OR {meta_expr} LIKE ?)")
        params.extend([f"%{norm_path}%", f"%kb_import/{norm_path}%"])
    exp_cat = ROOT_CATEGORY_MAP.get(parts[0])
    exp_vendor = DIRECTORY_VENDOR_MAP.get(parts[1]) if len(parts) == 2 else None
    sem_clauses, sem_params = [], []
    if exp_cat and "document_category" in document_columns and (cat_vals := document_category_query_values(parts[0])):
        sem_clauses.append(f"LOWER(COALESCE({table_alias}.document_category, '')) IN ({', '.join('?' for _ in cat_vals)})")
        sem_params.extend(cat_vals)
    sem_complete = bool(exp_cat and "document_category" in document_columns and (len(parts) == 1 or (exp_vendor and "vendor" in document_columns)))
    if sem_complete and len(parts) == 2 and exp_vendor:
        sem_clauses.append(f"LOWER(COALESCE({table_alias}.vendor, '')) = ?")
        sem_params.append(str(exp_vendor).strip().lower())
    if sem_complete and sem_clauses:
        sem_sql = " AND ".join(sem_clauses)
        if has_meta:
            clauses.append(f"(({meta_expr} = '' OR {meta_expr} NOT LIKE ?) AND ({sem_sql}))")
            params.extend(["%knowledge_directory_path%", *sem_params])
        else:
            clauses.append(f"({sem_sql})")
            params.extend(sem_params)
    return (f"({' OR '.join(clauses)})", params) if clauses else ("1 = 0", [])

def _decode_json_value(value: Any, default: Any) -> Any:
    if isinstance(value, (dict, list)): return value
    if value in (None, ""): return default
    try: return json.loads(str(value))
    except (TypeError, ValueError): return default

def _safe_chunk_detail_value(value: Any, *, depth: int = 0) -> Any:
    if depth > 3: return "[truncated]"
    if isinstance(value, dict):
        return {str(k)[:120]: _safe_chunk_detail_value(v, depth=depth + 1) for k, v in list(value.items())[:128] if not _CHUNK_DETAIL_SENSITIVE_KEY_RE.search(str(k))}
    if isinstance(value, (list, tuple, set)):
        return [_safe_chunk_detail_value(i, depth=depth + 1) for i in list(value)[:128]]
    if isinstance(value, str): return value[:_CHUNK_DETAIL_MAX_TEXT]
    if isinstance(value, (int, float, bool)) or value is None: return value
    return str(value)[:_CHUNK_DETAIL_MAX_TEXT]

class KnowledgeDocumentActionError(ValueError):
    def __init__(self, code: str, message: str, *, status_code: int = 400):
        super().__init__(message)
        self.code, self.message, self.status_code = code, message, status_code

class KnowledgeService:
    def create_knowledge_base(self, name: str, description: Optional[str] = None, created_by: Optional[str] = "admin", tenant_id: str | None = None, acl: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        tenant_id, now_iso, kb_id = tenant_id_for_write(requested=tenant_id), _now_iso(), f"kb_{uuid.uuid4().hex[:12]}"
        with get_db_connection() as conn:
            conn.execute("INSERT INTO ai_knowledge_base (id, name, description, enabled, created_by, tenant_id, acl_json, created_at) VALUES (?, ?, ?, 1, ?, ?, ?, ?)", (kb_id, name, description, created_by, tenant_id, json.dumps(acl or {}, ensure_ascii=False), now_iso))
            conn.commit()
        return {"id": kb_id, "name": name, "description": description, "tenant_id": tenant_id, "acl": acl or {}, "created_at": now_iso}

    def list_knowledge_bases(self, tenant_id: str | None = None) -> List[Dict[str, Any]]:
        with get_db_connection() as conn:
            tf, tp = _legacy_tenant_filter(tenant_id)
            rows = conn.execute("SELECT id, name, description, enabled, created_by, tenant_id, acl_json, created_at FROM ai_knowledge_base WHERE enabled = 1" + tf + " ORDER BY created_at, id", tp).fetchall()
        return [{"id": r[0], "name": r[1], "description": r[2], "enabled": bool(r[3]), "created_by": r[4], "tenant_id": r[5], "acl": _decode_json_value(r[6], {}) if isinstance(_decode_json_value(r[6], {}), dict) else {}, "created_at": r[7]} for r in rows]

    def get_or_create_default_knowledge_base(self, tenant_id: str | None = None, created_by: str = "admin") -> Dict[str, Any]:
        kbs = self.list_knowledge_bases(tenant_id=tenant_id)
        return kbs[0] if kbs else self.create_knowledge_base(name="Default KB", description="Enterprise network knowledge base", created_by=created_by, tenant_id=tenant_id_for_write(requested=tenant_id))

    @staticmethod
    def _directory_node_from_row(row: Any) -> Dict[str, Any]:
        return {"id": row[0], "knowledge_base_id": row[1], "tenant_id": row[2], "parent_id": row[3], "name": row[4], "path": row[5], "depth": int(row[6] or 0), "is_system": bool(row[7]), "sort_order": int(row[8] or 0), "created_by": row[9], "created_at": row[10], "updated_at": row[11], "children": []}

    @staticmethod
    def _validate_directory_name(name: str) -> str:
        val = str(name or "").strip()
        if not val: raise ValueError("目录名称不能为空")
        if len(val) > 80: raise ValueError("目录名称不能超过 80 个字符")
        if val in {".", ".."} or "/" in val or "\\" in val: raise ValueError("目录名称不能包含路径分隔符或 . / ..")
        if _DIRECTORY_CONTROL_CHARS.search(val): raise ValueError("目录名称不能包含控制字符")
        return val

    @staticmethod
    def _ensure_default_directories(cursor, knowledge_base_id: str, tenant_id: str, created_by: str) -> None:
        if cursor.execute("SELECT defaults_seeded FROM ai_knowledge_directory_state WHERE knowledge_base_id = ? AND tenant_id = ?", (knowledge_base_id, tenant_id)).fetchone():
            return
        now = _now_iso()
        cursor.execute("INSERT INTO ai_knowledge_directory_state (knowledge_base_id, tenant_id, defaults_seeded, created_at, updated_at) VALUES (?, ?, 1, ?, ?) ON CONFLICT (knowledge_base_id, tenant_id) DO NOTHING", (knowledge_base_id, tenant_id, now, now))
        if getattr(cursor, "rowcount", 1) == 0: return
        existing = {str(r[1]): str(r[0]) for r in cursor.execute("SELECT id, path FROM ai_knowledge_directory WHERE knowledge_base_id = ? AND tenant_id = ?", (knowledge_base_id, tenant_id)).fetchall()}
        ins_sql = "INSERT INTO ai_knowledge_directory (id, knowledge_base_id, tenant_id, parent_id, name, path, depth, is_system, sort_order, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)"
        for r_ord, r_name in enumerate(_DEFAULT_DIRECTORY_NAMES):
            rid = existing.get(r_name)
            if not rid:
                rid = f"dir_{uuid.uuid4().hex[:12]}"
                cursor.execute(ins_sql, (rid, knowledge_base_id, tenant_id, None, r_name, r_name, 0, r_ord, created_by, now, now))
                existing[r_name] = rid
            for v_ord, v_name in enumerate(_DEFAULT_VENDOR_DIRECTORY_NAMES):
                vp = f"{r_name}/{v_name}"
                if vp not in existing:
                    vid = f"dir_{uuid.uuid4().hex[:12]}"
                    cursor.execute(ins_sql, (vid, knowledge_base_id, tenant_id, rid, v_name, vp, 1, v_ord, created_by, now, now))
                    existing[vp] = vid

    def list_knowledge_directories(self, knowledge_base_id: str, tenant_id: str | None = None, created_by: str = "admin") -> Dict[str, Any]:
        with get_db_connection() as conn:
            cur = conn.cursor()
            self._ensure_default_directories(cur, knowledge_base_id, tenant_id_for_write(requested=tenant_id), created_by)
            conn.commit()
            tf, tp = _legacy_tenant_filter(tenant_id)
            rows = cur.execute(_DIR_SELECT + " WHERE knowledge_base_id = ?" + tf + " ORDER BY depth ASC, sort_order ASC, LOWER(name) ASC, name ASC, tenant_id ASC, id ASC", [knowledge_base_id, *tp]).fetchall()
            nodes = {str(r[0]): self._directory_node_from_row(r) for r in rows}
        roots: List[Dict[str, Any]] = []
        for n in nodes.values():
            pid = n["parent_id"]
            (nodes[str(pid)]["children"] if pid and str(pid) in nodes else roots).append(n)
        key_fn = lambda c: (c["sort_order"], str(c["name"]).lower(), c["name"], str(c["tenant_id"]), str(c["id"]))
        def sort_tree(items: List[Dict[str, Any]]) -> None:
            items.sort(key=key_fn)
            for item in items: sort_tree(item["children"])
        sort_tree(roots)
        return {"items": roots, "total": len(nodes)}

    def create_knowledge_directory(self, knowledge_base_id: str, name: str, parent_id: Optional[str] = None, tenant_id: str | None = None, created_by: str = "admin") -> Dict[str, Any]:
        dname = self._validate_directory_name(name)
        with get_db_connection() as conn:
            cur, tenant_id, parent = conn.cursor(), tenant_id_for_write(requested=tenant_id), None
            if parent_id:
                parent = cur.execute("SELECT id, path, depth, tenant_id FROM ai_knowledge_directory WHERE id = ? AND knowledge_base_id = ?", (parent_id, knowledge_base_id)).fetchone()
                if not parent: raise ValueError("父目录不存在")
                tenant_id = str(parent[3] or "tenant-default")
            self._ensure_default_directories(cur, knowledge_base_id, tenant_id, created_by)
            dpath, depth = (f"{parent[1]}/{dname}", int(parent[2] or 0) + 1) if parent else (dname, 0)
            p_clause, p_params = ("parent_id = ?", (parent[0],)) if parent else ("parent_id IS NULL", ())
            if cur.execute(f"SELECT id FROM ai_knowledge_directory WHERE knowledge_base_id = ? AND tenant_id = ? AND {p_clause} AND LOWER(name) = LOWER(?)", (knowledge_base_id, tenant_id, *p_params, dname)).fetchone():
                raise ValueError("同级目录已存在同名目录")
            sort_ord = int((cur.execute(f"SELECT COALESCE(MAX(sort_order), -1) FROM ai_knowledge_directory WHERE knowledge_base_id = ? AND tenant_id = ? AND {p_clause}", (knowledge_base_id, tenant_id, *p_params)).fetchone() or [-1])[0] or -1) + 1
            now, did = _now_iso(), f"dir_{uuid.uuid4().hex[:12]}"
            try:
                cur.execute("INSERT INTO ai_knowledge_directory (id, knowledge_base_id, tenant_id, parent_id, name, path, depth, is_system, sort_order, created_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?)", (did, knowledge_base_id, tenant_id, parent[0] if parent else None, dname, dpath, depth, sort_ord, created_by, now, now))
            except Exception as exc:
                conn.rollback(); raise ValueError("目录已存在或无法创建") from exc
            conn.commit()
            row = cur.execute(_DIR_SELECT + " WHERE id = ?", (did,)).fetchone()
            if not row: raise RuntimeError("目录创建后无法读取")
            return self._directory_node_from_row(row)

    def rename_knowledge_directory(self, directory_id: str, name: str, tenant_id: str | None = None) -> Dict[str, Any]:
        dname = self._validate_directory_name(name)
        with get_db_connection() as conn:
            cur = conn.cursor()
            row = cur.execute("SELECT id, knowledge_base_id, tenant_id, parent_id, name, path, depth FROM ai_knowledge_directory WHERE id = ?", (directory_id,)).fetchone()
            if not row: raise ValueError("目录不存在")
            kb_id, tid, pid, old_path = row[1], str(row[2] or "tenant-default"), row[3], str(row[5])
            p_clause, p_params = ("parent_id = ?", (pid,)) if pid else ("parent_id IS NULL", ())
            if cur.execute(f"SELECT id FROM ai_knowledge_directory WHERE knowledge_base_id = ? AND tenant_id = ? AND {p_clause} AND LOWER(name) = LOWER(?) AND id <> ?", (kb_id, tid, *p_params, dname, directory_id)).fetchone():
                raise ValueError("同级目录已存在同名目录")
            parent_path = old_path.rsplit("/", 1)[0] if "/" in old_path else ""
            new_path, now = (f"{parent_path}/{dname}" if parent_path else dname), _now_iso()
            desc = cur.execute("SELECT id, path FROM ai_knowledge_directory WHERE knowledge_base_id = ? AND tenant_id = ? AND (path = ? OR path LIKE ?)", (kb_id, tid, old_path, f"{old_path}/%")).fetchall()
            try:
                path_pairs, child_updates = [], []
                for did, dpath in sorted(desc, key=lambda i: str(i[1]).count("/")):
                    dp = str(dpath)
                    rep = f"{new_path}{dp[len(old_path):]}"
                    path_pairs.append((rep, dp))
                    if str(did) == str(directory_id):
                        cur.execute("UPDATE ai_knowledge_directory SET name = ?, path = ?, updated_at = ? WHERE id = ?", (dname, rep, now, did))
                    else:
                        child_updates.append((rep, now, did))
                if child_updates: cur.executemany("UPDATE ai_knowledge_directory SET path = ?, updated_at = ? WHERE id = ?", child_updates)
                if path_pairs:
                    cur.execute("SAVEPOINT knowledge_directory_document_path")
                    try:
                        cur.executemany("UPDATE ai_document SET metadata_json = jsonb_set(COALESCE(metadata_json, '{}'::jsonb), '{knowledge_directory_path}', to_jsonb(?::text), true) WHERE metadata_json ->> 'knowledge_directory_path' = ?", path_pairs)
                        cur.execute("RELEASE SAVEPOINT knowledge_directory_document_path")
                    except Exception:
                        cur.execute("ROLLBACK TO SAVEPOINT knowledge_directory_document_path")
                        logger.warning("Directory rename could not update document directory paths")
            except Exception as exc:
                conn.rollback(); raise ValueError("目录重命名失败，可能存在路径冲突") from exc
            conn.commit()
            renamed = cur.execute(_DIR_SELECT + " WHERE id = ?", (directory_id,)).fetchone()
            if not renamed: raise RuntimeError("目录重命名后无法读取")
            return self._directory_node_from_row(renamed)

    def delete_knowledge_directory(self, directory_id: str, tenant_id: str | None = None) -> Dict[str, Any]:
        with get_db_connection() as conn:
            cur = conn.cursor()
            row = cur.execute("SELECT id, knowledge_base_id, tenant_id, path, is_system FROM ai_knowledge_directory WHERE id = ?", (directory_id,)).fetchone()
            if not row: raise ValueError("目录不存在")
            if bool(row[4]): raise ValueError("系统内置目录不可删除")
            ids = [i[0] for i in cur.execute("SELECT id FROM ai_knowledge_directory WHERE knowledge_base_id = ? AND tenant_id = ? AND (path = ? OR path LIKE ?) ORDER BY depth DESC", (row[1], str(row[2] or "tenant-default"), str(row[3]), f"{row[3]}/%")).fetchall()]
            if ids: cur.execute(f"DELETE FROM ai_knowledge_directory WHERE id IN ({','.join('?' for _ in ids)})", tuple(ids))
            conn.commit()
            return {"deleted_count": len(ids), "directory_id": directory_id}

    def get_knowledge_stats(self, tenant_id: str | None = None) -> Dict[str, Any]:
        with get_db_connection() as conn:
            tf, tp = _legacy_tenant_filter(tenant_id)
            jf, jp = _legacy_tenant_filter(tenant_id, alias="d.")
            total_docs = (conn.execute("SELECT COUNT(*) FROM ai_document WHERE status = 'active'" + tf, tp).fetchone() or [0])[0]
            total_chunks = (conn.execute("SELECT COUNT(*) FROM ai_document_chunk c JOIN ai_document d ON d.id = c.document_id WHERE d.status = 'active'" + jf, jp).fetchone() or [0])[0]
            total_vendors = (conn.execute("SELECT COUNT(DISTINCT vendor) FROM ai_document WHERE status = 'active' AND vendor IS NOT NULL AND vendor != 'all'" + tf, tp).fetchone() or [0])[0]
        return {"total_documents": total_docs, "total_chunks": total_chunks, "total_vendors": total_vendors, "ready_indexes": total_docs}

    def list_asset_vendor_platform_options(self) -> Dict[str, Any]:
        with get_db_connection() as conn:
            rows = conn.execute("SELECT TRIM(vendor), TRIM(platform), COUNT(*) FROM physical_assets WHERE asset_type = ? AND TRIM(COALESCE(vendor, '')) <> '' AND TRIM(COALESCE(platform, '')) <> '' GROUP BY TRIM(vendor), TRIM(platform) ORDER BY LOWER(TRIM(vendor)), LOWER(TRIM(platform))", ("network_device",)).fetchall()
        vendors: Dict[str, Dict[str, Any]] = {}
        asset_count = 0
        for r in rows:
            v, p, cnt = str(r[0] or "").strip(), str(r[1] or "").strip(), int(r[2] or 0)
            if v and p:
                vendors.setdefault(v, {"value": v, "label": v, "platforms": []})["platforms"].append({"value": p, "label": p, "asset_count": cnt})
                asset_count += cnt
        return {"source": "physical_assets", "asset_count": asset_count, "vendors": list(vendors.values())}

    @staticmethod
    def _build_document_where(document_columns: set[str], *, tenant_id: str | None = None, status: str = "active", knowledge_source_type: Optional[str] = None, knowledge_scope: Optional[str] = None, directory_path: Optional[str] = None, metadata_governance_status: str = "", semantic_filters: Optional[Dict[str, Any]] = None, search: str = "") -> tuple[List[str], List[Any]]:
        where, params = ["1 = 1"], []
        tf, tp = _legacy_tenant_filter(tenant_id, alias="d.")
        if tf: where.append(tf.removeprefix(" AND ")); params.extend(tp)
        norm_st = str(status or "active").strip().lower()
        if norm_st not in _ALLOWED_STATUSES: norm_st = "active"
        if norm_st != "all": where.append("d.status = ?"); params.append(norm_st)
        if knowledge_source_type: where.append("d.knowledge_source_type = ?"); params.append(knowledge_source_type)
        if (stypes := {"official": _OFFICIAL_KNOWLEDGE_TYPES, "enterprise": _ENTERPRISE_KNOWLEDGE_TYPES}.get(str(knowledge_scope or "").strip().lower())):
            where.append(f"d.knowledge_source_type IN ({', '.join('?' for _ in stypes)})"); params.extend(stypes)
        if directory_path and directory_path.strip():
            dsql, dparams = _directory_filter_sql(directory_path, document_columns)
            where.append(dsql); params.extend(dparams)
        norm_gov = str(metadata_governance_status or "").strip().lower()
        if norm_gov:
            if norm_gov not in _ALLOWED_GOV: where.append("1 = 0")
            elif norm_gov != "all":
                if "metadata_governance_status" not in document_columns: where.append("1 = 0")
                else: where.append("d.metadata_governance_status = ?"); params.append(norm_gov)
        for col, val in (semantic_filters or {}).items():
            nv = str(val or "").strip().lower()
            if not nv: continue
            if col not in document_columns: where.append("1 = 0"); continue
            if col == "document_category":
                cvals = document_category_query_values(val)
                if not cvals: where.append("1 = 0"); continue
                where.append(f"LOWER(COALESCE(d.{col}, '')) IN ({', '.join('?' for _ in cvals)})"); params.extend(cvals)
            else:
                if col == "vendor": nv = canonical_vendor(val).lower()
                where.append(f"LOWER(COALESCE(d.{col}, '')) = ?"); params.append(nv)
        if (term := (search or "").strip().lower()):
            sc = ["LOWER(COALESCE(d.name, '')) LIKE ?", "LOWER(COALESCE(d.vendor, '')) LIKE ?", "LOWER(COALESCE(d.platform, '')) LIKE ?"]
            if "metadata_json" in document_columns: sc.append("LOWER(COALESCE(CAST(d.metadata_json AS TEXT), '')) LIKE ?")
            where.append(f"({' OR '.join(sc)})"); params.extend([f"%{term}%"] * len(sc))
        return where, params

    def list_documents(self, knowledge_source_type: Optional[str] = None, directory_path: Optional[str] = None, knowledge_scope: Optional[str] = None, tenant_id: str | None = None, search: str = "", vendor: str = "", product_family: str = "", product_series: str = "", product_model: str = "", os_family: str = "", os_generation: str = "", software_train: str = "", software_release: str = "", cli_platform: str = "", document_category: str = "", feature_domain: str = "", status: str = "active", source_trust_level: str = "", metadata_governance_status: str = "", page: int = 1, page_size: int = 20, sort_by: str = "created_at", sort_order: str = "desc", acl_user_id: Optional[str] = None, acl_roles: Optional[List[str]] = None, acl_site_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        safe_ps, req_p = min(max(int(page_size or 20), 1), 100), max(int(page or 1), 1)
        enforce_acl = acl_user_id is not None or acl_roles is not None or acl_site_ids is not None
        sort_col = {"created_at": "d.created_at", "name": "d.name", "vendor": "d.vendor", "platform": "d.platform", "status": "d.status", "chunk_count": "chunk_count"}.get(str(sort_by or "created_at").strip().lower(), "d.created_at")
        sort_dir = "ASC" if str(sort_order or "desc").strip().lower() == "asc" else "DESC"
        sem_filters = dict(vendor=vendor, product_family=product_family, product_series=product_series, product_model=product_model, os_family=os_family, os_generation=os_generation, software_train=software_train, software_release=software_release, cli_platform=cli_platform, document_category=document_category, feature_domain=feature_domain, source_trust_level=source_trust_level)
        with get_db_connection() as conn:
            cur = conn.cursor()
            doc_cols = self._table_columns(cur, "ai_document")
            where, params = self._build_document_where(doc_cols, tenant_id=tenant_id, status=status, knowledge_source_type=knowledge_source_type, knowledge_scope=knowledge_scope, directory_path=directory_path, metadata_governance_status=metadata_governance_status, semantic_filters=sem_filters, search=search)
            ws = " AND ".join(where)
            if not enforce_acl:
                total = int((cur.execute(f"SELECT COUNT(*) FROM ai_document d WHERE {ws}", params).fetchone() or [0])[0] or 0)
                total_pages = max(1, (total + safe_ps - 1) // safe_ps)
                cur_page, offset = min(req_p, total_pages), (min(req_p, total_pages) - 1) * safe_ps
            sql = f"SELECT d.id, d.knowledge_base_id, d.name, d.source, d.vendor, d.platform, d.status, d.knowledge_source_type, d.tenant_id, d.acl_json, d.source_trust_level, d.created_at, COUNT(c.id) AS chunk_count FROM ai_document d LEFT JOIN ai_document_chunk c ON c.document_id = d.id WHERE {ws} GROUP BY d.id, d.knowledge_base_id, d.name, d.source, d.vendor, d.platform, d.status, d.knowledge_source_type, d.tenant_id, d.acl_json, d.source_trust_level, d.created_at ORDER BY {sort_col} {sort_dir}, d.id ASC"
            rows = cur.execute(sql + ("" if enforce_acl else " LIMIT ? OFFSET ?"), params if enforce_acl else [*params, safe_ps, offset]).fetchall()
            if enforce_acl:
                rows = [r for r in rows if document_is_visible({"acl_json": r[9]}, user_id=acl_user_id, roles=acl_roles or [], site_ids=acl_site_ids or [])]
                total = len(rows)
                total_pages = max(1, (total + safe_ps - 1) // safe_ps)
                cur_page, offset = min(req_p, total_pages), (min(req_p, total_pages) - 1) * safe_ps
                rows = rows[offset:offset + safe_ps]
            sem_lookup: Dict[str, Dict[str, Any]] = {}
            avail_sem = [f for f in _SEMANTIC_FIELDS if f in doc_cols]
            if avail_sem and rows:
                for sr in cur.execute(f"SELECT id, {', '.join(avail_sem)} FROM ai_document WHERE id IN ({', '.join('?' for _ in rows)})", [r[0] for r in rows]).fetchall():
                    sem_lookup[str(sr[0])] = {f: sr[i + 1] for i, f in enumerate(avail_sem)}
            results = []
            for r in rows:
                sem = sem_lookup.get(str(r[0]), {})
                results.append({
                    "id": r[0], "knowledge_base_id": r[1], "name": r[2], "source": r[3], "vendor": r[4],
                    "platform": r[5] or sem.get("cli_platform"),
                    **{f: sem.get(f) for f in _SEMANTIC_FIELDS if f not in {"metadata_governance_status", "metadata_governance_reason", "exclude_from_rag"}},
                    "metadata_governance_status": sem.get("metadata_governance_status") or "ready",
                    "metadata_governance_reason": sem.get("metadata_governance_reason") or "",
                    "exclude_from_rag": bool(sem.get("exclude_from_rag")),
                    "status": r[6], "knowledge_source_type": r[7] or "user_document", "tenant_id": r[8] or "tenant-default",
                    "acl": parse_acl(r[9]), "source_trust_level": r[10] or "untrusted", "created_at": r[11], "chunk_count": int(r[12] or 0),
                })
            return {"items": results, "total": total, "page": cur_page, "page_size": safe_ps, "total_pages": total_pages}

    def list_document_facets(self, *, tenant_id: str | None = None, knowledge_source_type: Optional[str] = None, directory_path: Optional[str] = None, knowledge_scope: Optional[str] = None, status: str = "active", vendor: Optional[str] = None, product_family: Optional[str] = None, product_series: Optional[str] = None, metadata_governance_status: str = "", acl_user_id: Optional[str] = None, acl_roles: Optional[List[str]] = None, acl_site_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        enforce_acl = acl_user_id is not None or acl_roles is not None or acl_site_ids is not None
        with get_db_connection() as conn:
            cur = conn.cursor()
            doc_cols = self._table_columns(cur, "ai_document")
            if not {"vendor", "product_family", "product_series", "metadata_json"} <= doc_cols:
                return {"vendors": [], "families": [], "series": [], "unknown_count": 0}
            where, params = self._build_document_where(doc_cols, tenant_id=tenant_id, status=status, knowledge_source_type=knowledge_source_type, knowledge_scope=knowledge_scope, directory_path=directory_path, metadata_governance_status=metadata_governance_status, semantic_filters={"vendor": vendor, "product_family": product_family, "product_series": product_series})
            ws = " AND ".join(where)
            if enforce_acl:
                groups: Dict[tuple[Any, Any, Any], int] = {}
                unknown_count = 0
                for acl_j, rv, rf, rs in cur.execute(f"SELECT d.acl_json, d.vendor, d.product_family, d.product_series FROM ai_document d WHERE {ws}", params).fetchall():
                    if not document_is_visible({"acl_json": acl_j}, user_id=acl_user_id, roles=acl_roles or [], site_ids=acl_site_ids or []): continue
                    vals = (rv, rf, rs)
                    norm = [str(v or "").strip().upper() for v in vals]
                    if any(not v or v == "UNKNOWN" for v in norm) or norm[0] == "ALL": unknown_count += 1
                    groups[vals] = groups.get(vals, 0) + 1
                f_rows = [(*v, c) for v, c in sorted(groups.items(), key=lambda i: tuple(str(x or "").lower() for x in i[0]))[:500]]
            else:
                incomp = "(" + " OR ".join(f"NULLIF(TRIM(COALESCE(d.{c}, '')), '') IS NULL OR UPPER(TRIM(COALESCE(d.{c}, ''))) = 'UNKNOWN'" for c in ("vendor", "product_family", "product_series")) + ") OR UPPER(TRIM(COALESCE(d.vendor, ''))) = 'ALL'"
                unknown_count = int((cur.execute(f"SELECT COUNT(*) FROM ai_document d WHERE {ws} AND ({incomp})", params).fetchone() or [0])[0] or 0)
                f_rows = cur.execute(f"SELECT d.vendor, d.product_family, d.product_series, COUNT(*) FROM ai_document d WHERE {ws} GROUP BY d.vendor, d.product_family, d.product_series ORDER BY LOWER(COALESCE(d.vendor, '')), LOWER(COALESCE(d.product_family, '')), LOWER(COALESCE(d.product_series, '')) LIMIT 500", params).fetchall()
        vendors, families, series = {}, {}, {}
        for rv, rf, rs, cnt in f_rows:
            c = int(cnt or 0)
            for bucket, raw in ((vendors, rv), (families, rf), (series, rs)):
                if (nv := normalize_facet_value(raw)): bucket[nv] = bucket.get(nv, 0) + c
        fmt = lambda d: [{"value": k, "count": v} for k, v in sorted(d.items(), key=lambda i: (-i[1], i[0].lower()))]
        return {"vendors": fmt(vendors), "families": fmt(families), "series": fmt(series), "unknown_count": unknown_count}

    def get_document_detail(self, doc_id: str, tenant_id: str | None = None, *, include_inactive: bool = False, acl_user_id: Optional[str] = None, acl_roles: Optional[List[str]] = None, acl_site_ids: Optional[List[str]] = None) -> Optional[Dict[str, Any]]:
        with get_db_connection() as conn:
            cur = conn.cursor()
            doc_cols = self._table_columns(cur, "ai_document")
            base_cols = ["id", "knowledge_base_id", "name", "source", "vendor", "platform", "status", "knowledge_source_type", "tenant_id", "acl_json", "source_trust_level", "created_at", "updated_at"]
            opt_cols = [f for f in ("document_id", "original_content", "normalized_content", "metadata_json", "document_version", "index_version", "parser_version", "retrieval_index_version", "metadata_parse_status", "metadata_governance_status", "metadata_governance_reason") if f in doc_cols]
            sel_cols = base_cols + opt_cols
            tf, tp = _legacy_tenant_filter(tenant_id, alias="d.")
            st_clause = "" if include_inactive else " AND d.status = 'active'"
            row = cur.execute(f"SELECT {', '.join(f'd.{f}' for f in sel_cols)} FROM ai_document d WHERE d.id = ?{st_clause}" + tf, [doc_id, *tp]).fetchone()
            if not row: return None
            rv = dict(zip(sel_cols, row))
            if (acl_user_id is not None or acl_roles is not None or acl_site_ids is not None) and not document_is_visible({"acl_json": rv.get("acl_json")}, user_id=acl_user_id, roles=acl_roles or [], site_ids=acl_site_ids or []):
                return None
            meta_val = _decode_json_value(rv.get("metadata_json"), {})
            if not isinstance(meta_val, dict): meta_val = {}
            c_cols = self._table_columns(cur, "ai_document_chunk")
            sel_cf = [f for f in _CHUNK_DETAIL_FIELDS if f in c_cols]
            order = ([*(["COALESCE(c.ordinal, 0) ASC"] if "ordinal" in c_cols else []), *(["COALESCE(c.page, 0) ASC"] if "page" in c_cols else []), "c.created_at ASC", "c.id ASC"])
            raw_chunks = cur.execute(f"SELECT {', '.join(f'c.{f} AS {f}' for f in sel_cf)} FROM ai_document_chunk c WHERE c.document_id = ? ORDER BY {', '.join(order)}", (doc_id,)).fetchall()
            records: list[dict[str, Any]] = []
            for idx, rc in enumerate(raw_chunks):
                v = dict(zip(sel_cf, rc))
                cm = _decode_json_value(v.get("metadata_json"), {})
                hp = _decode_json_value(v.get("heading_path_json"), [])
                sl = _decode_json_value(v.get("source_locator_json"), {})
                nids = _decode_json_value(v.get("neighbor_chunk_ids_json"), [])
                records.append({
                    "id": v.get("id"), "page": int(v.get("page") or idx + 1), "section": v.get("section") or "General Overview",
                    "content": str(v.get("content") or "")[:_CHUNK_DETAIL_MAX_TEXT], "created_at": v.get("created_at"),
                    "parent_chunk_id": v.get("parent_chunk_id"), "chunk_role": v.get("chunk_role") or "standalone",
                    "chunk_type": v.get("chunk_type") or "concept", "ordinal": int(v.get("ordinal") or idx),
                    "metadata": _safe_chunk_detail_value(cm if isinstance(cm, dict) else {}),
                    "heading_path": _safe_chunk_detail_value(hp if isinstance(hp, list) else []),
                    "token_count": int(v.get("token_count") or 0), "content_hash": v.get("content_hash"),
                    "source_locator": _safe_chunk_detail_value(sl if isinstance(sl, dict) else {}),
                    "chunking_version": v.get("chunking_version"),
                    "document_version": v.get("document_version") or rv.get("document_version"),
                    "index_version": v.get("index_version") or rv.get("index_version"),
                    "parser_version": v.get("parser_version") or rv.get("parser_version"),
                    "neighbor_chunk_ids": [str(i) for i in (nids if isinstance(nids, list) else [])[:8] if i not in (None, "")],
                    "is_retrieval_candidate": bool(v.get("is_retrieval_candidate", 1)),
                })
            by_id = {str(i["id"]): i for i in records if i.get("id")}
            compact = lambda it: {"id": it["id"], "page": it["page"], "section": it["section"], "ordinal": it["ordinal"], "chunk_role": it["chunk_role"], "content": str(it["content"] or "")[:_CHUNK_DETAIL_MAX_TEXT]} if it else None
            chunks = []
            for idx, item in enumerate(records):
                nb = [by_id[nid] for nid in item.get("neighbor_chunk_ids", []) if nid in by_id and nid != str(item.get("id"))]
                if not nb:
                    nb = [c for c in (records[idx - 1] if idx > 0 else None, records[idx + 1] if idx + 1 < len(records) else None) if c is not None]
                enriched = {k: v for k, v in item.items() if k != "neighbor_chunk_ids"}
                enriched["parent_chunk"], enriched["neighbors"] = compact(by_id.get(str(item.get("parent_chunk_id") or ""))), [compact(n) for n in nb[:2]]
                chunks.append(enriched)
            rev_rows = cur.execute("SELECT id, revision_no, legacy_source_version_id, content_hash, status, lifecycle_status, mime_type, byte_size, canonical_url, source_kind, fetched_at, created_at FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type = 'document_revision' ORDER BY revision_no DESC, created_at DESC, id DESC", (str(rv.get("tenant_id") or "tenant-default"), doc_id)).fetchall() if cur.execute("SELECT 1 FROM information_schema.tables WHERE table_schema = current_schema() AND table_name = ?", ("ai_document_revision",)).fetchone() else []
            history = [{"id": r[0], "version_no": int(r[1] or 0), "source_version_id": r[2], "content_hash": r[3], "status": r[4], "lifecycle_status": r[5], "mime_type": r[6], "byte_size": int(r[7] or 0), "created_at": r[11] or r[10], "fetched_at": r[10]} for r in rev_rows]
            raw_srcs = [{"canonical_url": r[8], "source_kind": r[9], "source_version_id": r[2] or r[0], "status": r[4], "observed_at": r[10] or r[11]} for r in rev_rows]
            return {
                **{k: rv[k] for k in ("id", "knowledge_base_id", "name", "source", "vendor", "platform", "status", "created_at", "updated_at")},
                "knowledge_source_type": rv["knowledge_source_type"] or "user_document", "tenant_id": rv["tenant_id"] or "tenant-default",
                "acl": parse_acl(rv["acl_json"]), "source_trust_level": rv["source_trust_level"] or "untrusted",
                "document_id": rv.get("document_id"), "original_content": rv.get("original_content") or "", "normalized_content": rv.get("normalized_content") or "",
                "metadata": _safe_chunk_detail_value(meta_val), "document_version": rv.get("document_version"),
                "index_version": rv.get("index_version") or rv.get("retrieval_index_version"), "parser_version": rv.get("parser_version"),
                "metadata_parse_status": rv.get("metadata_parse_status"), "metadata_governance_status": rv.get("metadata_governance_status") or "ready",
                "metadata_governance_reason": rv.get("metadata_governance_reason") or "",
                "raw_source": {"source": rv["source"], "references": raw_srcs}, "source_version_history": history, "chunk_count": len(chunks), "chunks": chunks,
            }

    @staticmethod
    def _delete_doc_rows(cursor, doc_ids: List[str]) -> None:
        if not doc_ids: return
        ph = ",".join("?" for _ in doc_ids)
        cursor.execute(f"DELETE FROM ai_document_chunk WHERE document_id IN ({ph})", tuple(doc_ids))
        cursor.execute(f"DELETE FROM ai_document WHERE id IN ({ph})", tuple(doc_ids))

    def clear_sample_knowledge(self, tenant_id: str | None = None) -> Dict[str, Any]:
        with get_db_connection() as conn:
            cur = conn.cursor()
            tf, tp = _legacy_tenant_filter(tenant_id)
            doc_ids = [r[0] for r in cur.execute("SELECT id FROM ai_document WHERE knowledge_source_type = 'sample' " + tf, tp).fetchall()]
            self._delete_doc_rows(cur, doc_ids)
            conn.commit()
        retrieval_cache.invalidate_documents(doc_ids)
        return {"deleted_count": len(doc_ids)}

    def delete_document(self, doc_id: str, tenant_id: str | None = None) -> Dict[str, Any]:
        with get_db_connection() as conn:
            cur = conn.cursor()
            tf, tp = _legacy_tenant_filter(tenant_id)
            if not cur.execute("SELECT id FROM ai_document WHERE id = ? " + tf, [doc_id, *tp]).fetchone():
                return {"deleted": False, "error": "文档不存在"}
            self._delete_doc_rows(cur, [doc_id])
            conn.commit()
        retrieval_cache.invalidate_documents([doc_id])
        return {"deleted": True, "id": doc_id}

    def batch_delete_documents(self, doc_ids: List[str], tenant_id: str | None = None) -> Dict[str, Any]:
        if not doc_ids: return {"deleted_count": 0}
        with get_db_connection() as conn:
            cur = conn.cursor()
            tf, tp = _legacy_tenant_filter(tenant_id)
            matched = [r[0] for r in cur.execute(f"SELECT id FROM ai_document WHERE id IN ({','.join('?' for _ in doc_ids)}) " + tf, [*doc_ids, *tp]).fetchall()]
            self._delete_doc_rows(cur, matched)
            conn.commit()
        retrieval_cache.invalidate_documents(doc_ids)
        return {"deleted_count": len(matched), "requested": len(doc_ids)}

    @staticmethod
    def _safe_action_text(value: Any, *, field: str, maximum: int, required: bool = False) -> str:
        text = str(value or "").strip()
        if (required and not text) or len(text) > maximum or any(ord(c) < 32 or ord(c) == 127 for c in text):
            raise KnowledgeDocumentActionError("KNOWLEDGE_ACTION_INPUT_INVALID", f"{field} is invalid")
        return text

    @staticmethod
    def _action_json(value: Dict[str, Any]) -> Any:
        return _json_db_value(value)

    @staticmethod
    def _write_action_audit(*, action_id: str, action: str, document_id: str, tenant_id: str, actor_id: str, actor_username: str, status: str, impact: Dict[str, Any], reason: str, job_id: str | None = None) -> None:
        try:
            from services.audit_service import log_audit_event
            log_audit_event(event_type=f"knowledge_document_{action}", category="knowledge_document", severity="warning" if action in {"delete", "disable"} else "info", status="success" if status == "succeeded" else "open", summary=f"Knowledge document action {action} {status}", actor_id=actor_id, actor_username=actor_username, actor_role="knowledge_admin", target_type="ai_document", target_id=document_id, job_id=job_id, details={"action_id": action_id, "tenant_id": tenant_id, "action": action, "status": status, "reason": reason, "impact": impact})
        except Exception:
            return

    def _document_action_impact(self, cursor, row_values: Dict[str, Any]) -> Dict[str, Any]:
        doc_id, tid = str(row_values.get("id") or ""), str(row_values.get("tenant_id") or "tenant-default")
        c_cnt = int((cursor.execute("SELECT COUNT(*) FROM ai_document_chunk WHERE document_id = ?", (doc_id,)).fetchone() or [0])[0] or 0)
        r_cnt = int((cursor.execute("SELECT COUNT(*) FROM ai_document_revision WHERE tenant_id = ? AND document_id = ?", (tid, doc_id)).fetchone() or [0])[0] or 0)
        o_cnt = int((cursor.execute("SELECT COUNT(*) FROM ai_document_revision WHERE tenant_id = ? AND document_id = ? AND record_type IN ('source_observation', 'site_alert', 'lifecycle_event')", (tid, doc_id)).fetchone() or [0])[0] or 0)
        details = [*([{"type": "document_revision", "count": r_cnt - o_cnt}] if r_cnt else []), *([{"type": "v1_provenance_event", "count": o_cnt}] if o_cnt else [])]
        return {"documents": 1, "chunks": c_cnt, "indexes": c_cnt, "references": r_cnt, "reference_details": details, "reference_scope": "ai_document_revision"}

    def get_document_action_impact(self, *, doc_id: str, tenant_id: str | None = None, acl_user_id: Optional[str] = None, acl_roles: Optional[List[str]] = None, acl_site_ids: Optional[List[str]] = None) -> Dict[str, Any]:
        doc_id = self._safe_action_text(doc_id, field="document_id", maximum=256, required=True)
        del tenant_id
        enforce_acl = acl_user_id is not None or acl_roles is not None or acl_site_ids is not None
        with get_db_connection() as conn:
            cur = conn.cursor()
            cols = self._table_columns(cur, "ai_document")
            if enforce_acl and "acl_json" not in cols:
                raise KnowledgeDocumentActionError("KNOWLEDGE_DOCUMENT_NOT_FOUND", "document was not found", status_code=404)
            row = cur.execute(f"SELECT id, name, status, tenant_id, document_id, {'acl_json' if 'acl_json' in cols else 'NULL AS acl_json'} FROM ai_document WHERE id = ?", (doc_id,)).fetchone()
            if not row: raise KnowledgeDocumentActionError("KNOWLEDGE_DOCUMENT_NOT_FOUND", "document was not found", status_code=404)
            rv = dict(row) if hasattr(row, "keys") else dict(zip(("id", "name", "status", "tenant_id", "document_id", "acl_json"), row))
            if enforce_acl and not document_is_visible({"acl_json": rv.get("acl_json")}, user_id=acl_user_id, roles=acl_roles or [], site_ids=acl_site_ids or []):
                raise KnowledgeDocumentActionError("KNOWLEDGE_DOCUMENT_NOT_FOUND", "document was not found", status_code=404)
            return {"document_id": doc_id, "name": str(rv.get("name") or ""), "current_status": str(rv.get("status") or "active"), "impact": self._document_action_impact(cur, rv), "recovery": dict(_ACTION_RECOVERY), "safe_to_confirm": True}

    def execute_document_action(self, *, doc_id: str, action: str, tenant_id: str | None = None, actor_id: str = "system", actor_username: str = "system", confirm: bool = False, reason: str = "") -> Dict[str, Any]:
        action = self._safe_action_text(action, field="action", maximum=32, required=True).lower()
        if action not in _DOCUMENT_ACTIONS: raise KnowledgeDocumentActionError("KNOWLEDGE_ACTION_NOT_ALLOWED", "document action is not allowed")
        doc_id = self._safe_action_text(doc_id, field="document_id", maximum=256, required=True)
        del tenant_id
        ledger_tid = tenant_id_for_write()
        actor_id = self._safe_action_text(actor_id or "system", field="actor_id", maximum=256, required=True)
        actor_username = self._safe_action_text(actor_username or actor_id, field="actor_username", maximum=256, required=True)
        reason = self._safe_action_text(reason, field="reason", maximum=1024)
        if not confirm: raise KnowledgeDocumentActionError("KNOWLEDGE_ACTION_CONFIRMATION_REQUIRED", "explicit confirmation is required for this document action", status_code=409)
        action_id, now = f"kda_{uuid.uuid4().hex[:20]}", _now_iso()
        recovery = _ACTION_RECOVERY[action]
        with get_db_connection() as conn:
            cur = conn.cursor()
            row = cur.execute("SELECT id, name, status, tenant_id FROM ai_document WHERE id = ?", (doc_id,)).fetchone()
            if not row: raise KnowledgeDocumentActionError("KNOWLEDGE_DOCUMENT_NOT_FOUND", "document was not found", status_code=404)
            rv = dict(row) if hasattr(row, "keys") else dict(zip(("id", "name", "status", "tenant_id"), row))
            doc_tid, impact = str(rv.get("tenant_id") or "tenant-default"), self._document_action_impact(cur, rv)
            cur.execute("INSERT INTO ai_knowledge_document_action (id, tenant_id, document_id, action, status, confirmed, actor_id, actor_username, reason, impact_json, recovery_json, created_at) VALUES (?, ?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?)", (action_id, ledger_tid, doc_id, action, "queued" if action in {"reparse", "rechunk", "reindex"} else "running", actor_id, actor_username, reason, self._action_json(impact), self._action_json({"recovery": recovery}), now))
            if action in {"disable", "enable", "delete"}:
                extra: Dict[str, Any] = {}
                if action == "delete":
                    self._delete_doc_rows(cur, [doc_id])
                else:
                    target, current = ("disabled" if action == "disable" else "active"), str(rv.get("status") or "active")
                    if current != target: cur.execute("UPDATE ai_document SET status = ?, updated_at = ? WHERE id = ?", (target, now, doc_id))
                    extra = {"idempotent": current == target, "previous_status": current, "current_status": target}
                cur.execute("UPDATE ai_knowledge_document_action SET status = 'succeeded', completed_at = ? WHERE id = ?", (now, action_id))
                conn.commit()
                self._write_action_audit(action_id=action_id, action=action, document_id=doc_id, tenant_id=ledger_tid, actor_id=actor_id, actor_username=actor_username, status="succeeded", impact=impact, reason=reason)
                retrieval_cache.invalidate_documents([doc_id])
                return {"action_id": action_id, "action": action, "document_id": doc_id, "status": "succeeded", **extra, "impact": impact, "recovery": {"recovery": recovery}}
            conn.commit()
        try:
            from ai.services.knowledge_reindex_service import knowledge_reindex_service
            job = knowledge_reindex_service.create_job(tenant_id=doc_tid, scope={"document_id": doc_id}, operation=action, action_id=action_id, run_async=True)
            job_id = str(job.get("id") or "")
            with get_db_connection() as conn:
                conn.execute("UPDATE ai_knowledge_document_action SET job_id = ? WHERE id = ?", (job_id, action_id))
                conn.commit()
            self._write_action_audit(action_id=action_id, action=action, document_id=doc_id, tenant_id=ledger_tid, actor_id=actor_id, actor_username=actor_username, status="queued", impact=impact, reason=reason, job_id=job_id)
            return {"action_id": action_id, "action": action, "document_id": doc_id, "status": "queued", "job_id": job_id, "impact": impact, "recovery": {"recovery": recovery}, "job": job}
        except Exception as exc:
            with get_db_connection() as conn:
                conn.execute("UPDATE ai_knowledge_document_action SET status = 'failed', error_code = ?, completed_at = ? WHERE id = ?", ("KNOWLEDGE_ACTION_JOB_CREATE_FAILED", _now_iso(), action_id))
                conn.commit()
            raise KnowledgeDocumentActionError("KNOWLEDGE_ACTION_JOB_CREATE_FAILED", "document action could not be queued", status_code=503) from exc

    def smart_chunk_markdown(self, markdown_text: str, max_chunk_size: int = 800) -> List[Dict[str, Any]]:
        return [c.to_dict() for c in ChunkingEngine().chunk(markdown_text, document_identity="compatibility", target_tokens_override=max_chunk_size)]

    @staticmethod
    def _table_columns(cursor, table_name: str) -> set[str]:
        cursor.execute(f"SELECT * FROM {table_name} WHERE 1 = 0")
        return {str(d[0]) for d in (cursor.description or [])}

    def add_document_and_chunk(self, knowledge_base_id: str, name: str, content: str, vendor: str = "all", platform: Optional[str] = None, knowledge_source_type: str = "user_document", chunk_size: int = 800, tenant_id: str = "tenant-default", acl: Optional[Dict[str, Any]] = None, source_trust_level: str = "internal", metadata: Optional[Dict[str, Any]] = None, source: Optional[str] = None, db_connection: Any = None, invalidate_cache: bool = True, diagnostic_callback: Optional[Callable[[str, str, Dict[str, Any]], None]] = None) -> Dict[str, Any]:
        tenant_id, now_iso, doc_id = tenant_id_for_write(requested=tenant_id), _now_iso(), f"doc_{uuid.uuid4().hex[:12]}"
        def notify(stage: str, st: str, **details: Any) -> None:
            if diagnostic_callback is not None:
                try: diagnostic_callback(str(stage), str(st), dict(details))
                except Exception: return
        notify("parse", "started")
        try:
            parsed = parse_knowledge_source(str(content or ""), filename=name)
            src_meta = metadata if isinstance(metadata, dict) else {}
            fm = validate_metadata(parsed.metadata, directory_path=src_meta.get("knowledge_directory_path") or src_meta.get("source_relative_path"), name=name, allow_missing_required=parsed.metadata_parse_status == "missing")
        except KnowledgeSourceParseError as exc:
            notify("parse", "failed", error_type=type(exc).__name__, error_code=exc.code)
            raise ValueError(f"知识文档文件格式无法解析: {exc.message}") from exc
        except (MetadataParseError, MetadataValidationError) as exc:
            notify("parse", "failed", error_type=type(exc).__name__)
            raise ValueError(f"知识文档 Metadata 无法索引: {exc}") from exc
        notify("parse", "completed", parser_version=parsed.parser_version, metadata_parse_status=parsed.metadata_parse_status)
        merged = merge_metadata(fm, src_meta)
        if parsed.metadata_parse_status == "missing":
            if vendor and str(vendor).lower() != "all": merged.setdefault("vendor", vendor)
            if platform and str(platform).lower() != "all": merged.setdefault("cli_platform", platform)
        norm_md = parsed.content.strip()
        content_hash = hashlib.sha256(norm_md.encode("utf-8")).hexdigest()
        for k, v in (("document_id", doc_id), ("status", "active"), ("exclude_from_rag", False), ("document_version", str(merged.get("source_version") or content_hash[:16])), ("parser_version", ChunkingEngine.parser_version), ("index_version", ChunkingEngine.default_index_version)):
            merged.setdefault(k, v)
        doc_vendor = str(merged.get("vendor") or vendor or "all")
        doc_platform = None if str(merged.get("cli_platform") or "").strip().lower() == "all" else merged.get("cli_platform")
        if not str(merged.get("knowledge_directory_path") or "").strip():
            merged.update(directory_metadata_for_document(merged.get("document_category") or "hardware", doc_vendor))
        gov_in = {**merged, **({"vendor": vendor} if not str(merged.get("vendor") or "").strip() and str(vendor or "").strip().lower() != "all" else {})}
        gov_st, gov_reason = metadata_governance(gov_in, name=name)
        merged.update({"metadata_governance_status": gov_st, "metadata_governance_reason": gov_reason, **({"exclude_from_rag": True} if gov_st == "pending_review" else {})})
        sem_cols = metadata_columns(merged)
        notify("chunk", "started")
        try:
            chunks = ChunkingEngine().chunk(norm_md, document_identity=doc_id, document_metadata={**merged, "vendor": doc_vendor, "platform": doc_platform, "knowledge_source_type": knowledge_source_type, "tenant_id": tenant_id, "source_trust_level": source_trust_level, "verified_version": merged.get("verified_version")}, target_tokens_override=chunk_size)
        except Exception as exc:
            notify("chunk", "failed", error_type=type(exc).__name__); raise
        notify("chunk", "completed", chunk_count=len(chunks))
        notify("embedding", "started", chunk_count=len(chunks))
        try:
            vecs = embed_documents_batch([c.embedding_content for c in chunks], provider=embedding_provider, tenant_id=tenant_id, task_id=f"knowledge-ingestion:{doc_id}", idempotency_namespace=f"knowledge:{tenant_id}")
        except Exception as exc:
            notify("embedding", "failed", error_type=type(exc).__name__, error_code=getattr(exc, "code", None))
            if not isinstance(exc, (EmbeddingProviderError, SecurityBlocked)): raise
            raise ValueError(f"知识文档 Embedding 无法索引: {exc}") from exc
        contract, emb_info = embedding_contract(embedding_provider), embedding_metadata()
        notify("embedding", "completed", vector_count=len(vecs), embedding_dimensions=contract.dimensions, embedding_model=str(emb_info.get("embedding_model") or ""))
        sem_batch = semantic_vectors.embed_chunks([c.embedding_content for c in chunks], tenant_id=tenant_id, task_id=f"knowledge-ingestion-semantic:{doc_id}")
        if sem_batch.status != "disabled":
            notify("semantic_embedding", "completed" if sem_batch.status == "ok" else "degraded", vector_count=sum(1 for v in sem_batch.vectors if v is not None), error_code=sem_batch.error_code)
        owns_conn = db_connection is None
        notify("database", "started", chunk_count=len(chunks))
        with (get_db_connection() if owns_conn else nullcontext(db_connection)) as conn:
            cur = conn.cursor()
            doc_cols = self._table_columns(cur, "ai_document")
            doc_vals = {
                "id": doc_id, "knowledge_base_id": knowledge_base_id, "name": name, "source": str(source or "upload"),
                "vendor": doc_vendor, "platform": doc_platform, "status": "active", "knowledge_source_type": knowledge_source_type,
                "tenant_id": tenant_id, "acl_json": json.dumps(acl or {}, ensure_ascii=False), "source_trust_level": source_trust_level,
                "metadata_json": _json_db_value(merged), "normalized_content": norm_md, "fts_text": f"{name}\n{norm_md}",
                "original_content": parsed.original_content, "content_hash": content_hash, "chunking_version": "v2",
                "ingestion_status": "pending_review" if gov_st == "pending_review" else "ready",
                "metadata_parse_status": parsed.metadata_parse_status, "metadata_parse_error": parsed.metadata_parse_error,
                "chunker_version": ChunkingEngine.chunker_version, "parser_version": merged.get("parser_version"),
                "document_version": merged.get("document_version"), "index_version": merged.get("index_version"),
                "embedding_mode": contract.mode, "embedding_contract_version": contract.contract_version,
                "created_at": now_iso, "updated_at": now_iso, **sem_cols,
                "embedding_model": emb_info.get("embedding_model"), "embedding_dimensions": emb_info.get("embedding_dimensions"),
                "embedding_version": emb_info.get("embedding_version"), "exclude_from_rag": 1 if merged.get("exclude_from_rag") else 0,
            }
            doc_vals = {k: v for k, v in doc_vals.items() if k in doc_cols}
            dcols = list(doc_vals)
            cur.execute(f"INSERT INTO ai_document ({', '.join(dcols)}) VALUES ({', '.join('?' for _ in dcols)})", [doc_vals[k] for k in dcols])
            c_cols = self._table_columns(cur, "ai_document_chunk")
            assert_pgvector_column_compatible(cur, column="embedding_vector", expected_dimensions=contract.dimensions)
            if sem_batch.status == "ok": sem_batch = semantic_vectors.guard_column(cur, sem_batch)
            c_ordered: list[str] | None = None
            c_rows: list[tuple[Any, ...]] = []
            shared_meta = {k: v for k, v in sem_cols.items() if k != "document_id" and k in c_cols}
            for idx, (chk, vec) in enumerate(zip(chunks, vecs)):
                sec = chk.to_dict()["section"]
                c_meta = chunk_projection_metadata({**merged, **chk.metadata, "chunk_idx": idx, "chunk_index": idx, "knowledge_source_type": knowledge_source_type, "tenant_id": tenant_id, "source_trust_level": source_trust_level, "section": sec})
                c_vals = {
                    "id": chk.chunk_id, "document_id": doc_id, "content": chk.raw_content, "raw_content": chk.raw_content,
                    "embedding_content": chk.embedding_content, "embedding": json.dumps(vec), "embedding_vector": json.dumps(vec, separators=(",", ":")),
                    "search_text": f"{sec}\n{chk.embedding_content}", "retrieval_index_version": "retrieval-v1", "metadata_json": _json_db_value(c_meta),
                    "page": int(chk.page or chk.source_locator.get("line_start") or idx + 1), "section": sec, "created_at": now_iso,
                    "parent_chunk_id": chk.parent_chunk_id, "chunk_role": chk.chunk_role, "chunk_type": chk.chunk_type, "ordinal": chk.ordinal,
                    "heading_path_json": json.dumps(list(chk.heading_path), ensure_ascii=False), "token_count": chk.token_count,
                    "content_hash": chk.content_hash, "source_locator_json": json.dumps(chk.source_locator, ensure_ascii=False),
                    "chunking_version": "v2", "is_retrieval_candidate": 1 if chk.is_retrieval_candidate else 0, "oversize_reason": chk.oversize_reason,
                    "chunker_version": ChunkingEngine.chunker_version, "structure_types_json": json.dumps(list(chk.structure_types), ensure_ascii=False),
                    "neighbor_chunk_ids_json": json.dumps(list(chk.neighbor_chunk_ids), ensure_ascii=False), "parser_version": chk.parser_version,
                    "document_version": chk.document_version, "index_version": chk.index_version, "embedding_mode": contract.mode,
                    "embedding_contract_version": contract.contract_version, **shared_meta, "chunk_index": idx,
                    "embedding_model": emb_info.get("embedding_model"), "embedding_dimensions": len(vec), "embedding_version": emb_info.get("embedding_version"),
                    **sem_batch.columns_for(idx, chk.embedding_content, now=now_iso),
                }
                if c_ordered is None: c_ordered = [k for k in c_vals if k in c_cols]
                c_rows.append(tuple(c_vals.get(k) for k in c_ordered))
            if c_rows and c_ordered:
                execute_values_batch(cur, f"INSERT INTO ai_document_chunk ({', '.join(c_ordered)}) VALUES ({', '.join('?' for _ in c_ordered)})", c_rows)
            if owns_conn: conn.commit()
        notify("database", "completed", chunk_count=len(chunks))
        if invalidate_cache: retrieval_cache.invalidate_documents([doc_id])
        return {"document_id": doc_id, "name": name, "chunk_count": len(chunks), "knowledge_source_type": knowledge_source_type, "tenant_id": tenant_id, "source_trust_level": source_trust_level, "chunking_version": "v2", "content_hash": content_hash}

knowledge_service = KnowledgeService()
