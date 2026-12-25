"""Embedding provider abstraction used by ingestion and retrieval."""
from __future__ import annotations
import hashlib, json, logging, math, os, re, threading, time, uuid
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable, Iterable, List, Mapping, Sequence
from urllib.parse import urlparse
from ai.security.sidecar_host import is_deployment_local_host
from ai.security.provider_proxy import assert_provider_proxy_allowed, resolve_provider_proxy_url

logger = logging.getLogger(__name__)
_DB_EMBEDDING_SELECT = (
    "SELECT m.model_code, p.id, p.name, p.provider_type, p.base_url, p.api_key_encrypted, p.proxy_url, p.proxy_url_encrypted, "
    "p.approved_endpoint_patterns_json, p.data_region, p.allowed_data_classification, p.no_training_confirmed, "
    "p.retention_days, p.data_processing_agreement_ref, p.timeout, p.agreement_reviewed_at "
    "FROM ai_model m JOIN ai_provider p ON p.id = m.provider_id "
    "WHERE LOWER(COALESCE(m.model_type, '')) = 'embedding' AND m.enabled = 1 AND p.enabled = 1 "
)

class EmbeddingProviderError(RuntimeError):
    def __init__(self, message: str, *, reason_code: str = "AI_EMBEDDING_PROVIDER_ERROR") -> None:
        super().__init__(message)
        self.reason_code = reason_code

@dataclass(frozen=True)
class EmbeddingContract:
    model_id: str
    dimensions: int
    version: str
    mode: str
    def __post_init__(self) -> None:
        if self.dimensions <= 0:
            raise ValueError("embedding dimensions must be positive")
    @property
    def contract_version(self) -> str:
        return f"{self.model_id}:{self.version}:{self.dimensions}"

class BaseEmbeddingProvider:
    model_id, dimensions, version, mode, batch_size = "base", 1536, "v1", "provider", 32
    def embed_documents(self, texts: Sequence[str], **_: Any) -> List[List[float]]:
        return [self.embed_text(t) for t in texts]
    def embed_query(self, text: str) -> List[float]:
        return self.embed_text(text)
    def embed_text(self, text: str, dimensions: int | None = None) -> List[float]:
        raise NotImplementedError
    def contract(self) -> EmbeddingContract:
        return EmbeddingContract(str(getattr(self, "model_id", "unknown")), int(getattr(self, "dimensions", 0) or 0), str(getattr(self, "version", "unknown")), str(getattr(self, "mode", "provider")))

class ExternalEmbeddingProvider(BaseEmbeddingProvider):
    mode = "external"
    def __init__(self, transport: Callable[[Sequence[str], Mapping[str, Any]], Sequence[Sequence[float]]], *, model_id: str, dimensions: int, version: str = "v1", provider_type: str = "external", base_url: str | None = None, provider_no_training_confirmed: bool = False, provider_retention_days: int | None = None, provider_data_processing_agreement_ref: str | None = None, provider_agreement_reviewed_at: str | None = None, security_gateway: Any | None = None) -> None:
        self.transport, self.model_id, self.dimensions, self.version = transport, model_id, int(dimensions), version
        self.provider_type, self.base_url, self.security_gateway = provider_type, base_url, security_gateway
        self.provider_no_training_confirmed = provider_no_training_confirmed
        self.provider_retention_days = provider_retention_days
        self.provider_data_processing_agreement_ref = provider_data_processing_agreement_ref
        self.provider_agreement_reviewed_at = provider_agreement_reviewed_at

    def _gateway(self) -> Any:
        if self.security_gateway is not None: return self.security_gateway
        from ai.security.gateway import ai_security_gateway
        return ai_security_gateway

    def embed_documents(self, texts: Sequence[str], *, tenant_id: str = "tenant-default", task_id: str = "embedding", user_id: str | None = None, idempotency_key: str | None = None, provider_id: str | None = None, data_region: str | None = None, allowed_data_classification: str | None = None, **_: Any) -> List[List[float]]:
        if not texts: return []
        secure = self._gateway().protect_embedding(
            texts, tenant_id=tenant_id, task_id=task_id, user_id=user_id, provider_type=self.provider_type,
            idempotency_key=idempotency_key, provider_id=provider_id, model_id=self.model_id, data_region=data_region,
            provider_allowed_classification=allowed_data_classification, provider_no_training_confirmed=self.provider_no_training_confirmed,
            provider_retention_days=self.provider_retention_days, provider_data_processing_agreement_ref=self.provider_data_processing_agreement_ref,
            provider_base_url=self.base_url, provider_agreement_reviewed_at=self.provider_agreement_reviewed_at,
        )
        vectors = [list(v) for v in self.transport(secure.texts, secure.metadata)]
        if len(vectors) != len(texts):
            raise EmbeddingProviderError("Embedding provider returned an unexpected batch size")
        assert_embedding_compatible(vectors, expected_dimensions=self.dimensions)
        return vectors

    def embed_query(self, text: str, *, tenant_id: str = "tenant-default", task_id: str = "embedding-query", user_id: str | None = None) -> List[float]:
        vecs = self.embed_documents([text], tenant_id=tenant_id, task_id=task_id, user_id=user_id)
        return vecs[0] if vecs else []

    def embed_text(self, text: str, dimensions: int | None = None) -> List[float]:
        if dimensions is not None and int(dimensions) != self.dimensions:
            raise EmbeddingProviderError("External provider dimensions are immutable")
        return self.embed_documents([text])[0]

class StableLocalEmbeddingProvider(BaseEmbeddingProvider):
    model_id, version = "local-hybrid-feature-v2", "v2"
    mode = os.environ.get("AI_EMBEDDING_MODE", "local")
    dimensions = int(os.environ.get("AI_EMBEDDING_DIMENSIONS", "1536"))
    _ascii_token_re = re.compile(r"[A-Za-z0-9_./:-]+")
    _han_run_re = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff]+")

    def _ensure_enabled(self) -> None:
        if str(self.mode).lower() in {"disabled", "off", "none"}:
            raise EmbeddingProviderError("No embedding provider is configured; set AI_EMBEDDING_MODE=local for explicit lexical-degraded mode or configure a real provider")

    @classmethod
    def _tokens(cls, text: str) -> list[str]:
        norm = str(text or "").lower()
        tokens = cls._ascii_token_re.findall(norm)
        for run in cls._han_run_re.findall(norm):
            tokens.extend(run)
            tokens.extend(run[i:i + 2] for i in range(max(0, len(run) - 1)))
            tokens.extend(run[i:i + 3] for i in range(max(0, len(run) - 2)))
        return [t for t in tokens if t]

    @staticmethod
    def _digest(token: str) -> bytes:
        return hashlib.sha256(token.encode("utf-8")).digest()

    def embed_text(self, text: str, dimensions: int | None = None) -> List[float]:
        self._ensure_enabled()
        size = int(dimensions or self.dimensions)
        if size <= 0: raise EmbeddingProviderError("Embedding dimensions must be positive")
        tokens = self._tokens(text)
        if not tokens: return [0.0] * size
        vec = [0.0] * size
        for tok in tokens:
            d = self._digest(tok)
            for off in range(0, len(d), 4):
                vec[int.from_bytes(d[off:off + 4], "big") % size] += 1.0 if d[(off // 4) % len(d)] & 1 else -1.0
        norm = math.sqrt(sum(v * v for v in vec))
        return [round(v / norm, 8) for v in vec] if norm else [0.0] * size

class SidecarEmbeddingProvider(BaseEmbeddingProvider):
    mode = "local_semantic"
    _DEFAULT_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "embedding-sidecar"})

    def __init__(self, endpoint: str | None = None, *, model_id: str | None = None, dimensions: int | None = None, version: str | None = None, token: str | None = None, query_timeout_seconds: float | None = None, batch_timeout_seconds: float | None = None, cooldown_seconds: float | None = None, batch_size: int | None = None, transport: Any = None, clock: Callable[[], float] = time.monotonic) -> None:
        raw = str(endpoint or os.environ.get("AI_EMBEDDING_SIDECAR_URL", "http://embedding-sidecar:8005")).strip().rstrip("/")
        if len(raw) > 2048: raise EmbeddingProviderError("Embedding sidecar endpoint is too long")
        parsed = urlparse(raw)
        try:
            host = (parsed.hostname or "").lower().rstrip(".")
            _ = parsed.port
        except ValueError as exc:
            raise EmbeddingProviderError("Embedding sidecar endpoint is malformed") from exc
        if parsed.scheme not in {"http", "https"} or not host or parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise EmbeddingProviderError("Embedding sidecar endpoint must be an HTTP(S) URL without credentials or query parameters")
        extra_hosts = {i.strip().lower().rstrip(".") for i in os.environ.get("AI_EMBEDDING_ALLOWED_HOSTS", "").split(",") if i.strip()}
        if any(h not in self._DEFAULT_HOSTS and not is_deployment_local_host(h) for h in extra_hosts):
            raise EmbeddingProviderError("AI_EMBEDDING_ALLOWED_HOSTS may only contain deployment-local hosts")
        if host not in (set(self._DEFAULT_HOSTS) | extra_hosts):
            raise EmbeddingProviderError("Embedding sidecar host is not in the local allowlist")
        self.endpoint = raw
        self.model_id = str(model_id or os.environ.get("AI_SEMANTIC_EMBEDDING_MODEL", "bge-m3"))
        self.dimensions = int(dimensions or os.environ.get("AI_SEMANTIC_EMBEDDING_DIMENSIONS", "1024"))
        self.version = str(version or os.environ.get("AI_SEMANTIC_EMBEDDING_VERSION", "bge-m3-int8-v1"))
        self.batch_size = max(1, min(int(batch_size or os.environ.get("AI_EMBEDDING_SIDECAR_BATCH", "32")), 64))
        self._token = token if token is not None else os.environ.get("AI_EMBEDDING_SIDECAR_TOKEN", "")
        self._query_timeout = max(0.05, min(float(query_timeout_seconds or int(os.environ.get("AI_EMBEDDING_QUERY_TIMEOUT_MS", "1500")) / 1000.0), 30.0))
        self._batch_timeout = max(1.0, min(float(batch_timeout_seconds or os.environ.get("AI_EMBEDDING_BATCH_TIMEOUT_SECONDS", "60")), 600.0))
        self._cooldown = max(0.0, float(cooldown_seconds if cooldown_seconds is not None else os.environ.get("AI_EMBEDDING_SIDECAR_COOLDOWN_SECONDS", "30")))
        self._transport, self._clock, self._lock = transport, clock, threading.Lock()
        self._unavailable_until, self._last_error, self._contract_checked, self._client = 0.0, None, False, None
        self._query_cache: "OrderedDict[str, list[float]]" = OrderedDict()
        self._query_cache_max = max(0, int(os.environ.get("AI_EMBEDDING_QUERY_CACHE_SIZE", "512")))

    def _http(self) -> Any:
        import httpx
        if self._client is None:
            with self._lock:
                if self._client is None:
                    self._client = httpx.Client(transport=self._transport, trust_env=False, headers={"Authorization": f"Bearer {self._token}"} if self._token else {}, limits=httpx.Limits(max_connections=8, max_keepalive_connections=4))
        return self._client

    def _fail(self, code: str, exc: Exception | None = None) -> EmbeddingProviderError:
        with self._lock:
            self._unavailable_until, self._last_error = self._clock() + self._cooldown, code
        err = EmbeddingProviderError(f"Embedding sidecar unavailable: {code}")
        if exc is not None: err.__cause__ = exc
        return err

    def _request(self, method: str, path: str, *, timeout: float, payload: Any = None) -> Any:
        if self._clock() < self._unavailable_until:
            raise EmbeddingProviderError(f"Embedding sidecar unavailable: {self._last_error or 'COOLDOWN'} (cooling down)")
        import httpx
        try:
            resp = self._http().request(method, f"{self.endpoint}{path}", json=payload, timeout=httpx.Timeout(timeout, connect=min(timeout, 2.0)))
        except httpx.TimeoutException as exc: raise self._fail("TIMEOUT", exc)
        except httpx.HTTPError as exc: raise self._fail("CONNECTION_FAILED", exc)
        if resp.status_code == 503: raise self._fail("NOT_READY")
        if resp.status_code in (401, 403): raise self._fail("UNAUTHORIZED")
        if resp.status_code >= 400: raise self._fail(f"HTTP_{resp.status_code}")
        try: return resp.json()
        except ValueError as exc: raise self._fail("INVALID_RESPONSE", exc)

    def _check_contract(self) -> None:
        if self._contract_checked: return
        info = self._request("GET", "/v1/info", timeout=self._query_timeout)
        if str(info.get("model_id")) != self.model_id or int(info.get("dimensions") or 0) != self.dimensions:
            raise self._fail("MODEL_CONTRACT_MISMATCH")
        if str(info.get("version") or "") != self.version:
            raise self._fail("MODEL_VERSION_MISMATCH")
        self._contract_checked = True

    def _embed(self, texts: Sequence[str], *, kind: str, timeout: float) -> List[List[float]]:
        self._check_contract()
        payload = self._request("POST", "/v1/embeddings", timeout=timeout, payload={"input": list(texts), "kind": kind})
        data = payload.get("data") if isinstance(payload, dict) else None
        if not isinstance(data, list) or len(data) != len(texts): raise self._fail("BATCH_SIZE_MISMATCH")
        vectors: List[List[float]] = []
        for v in data:
            if not isinstance(v, list) or len(v) != self.dimensions: raise self._fail("DIMENSION_MISMATCH")
            vals = [float(x) for x in v]
            if not all(math.isfinite(x) for x in vals): raise self._fail("NON_FINITE_VECTOR")
            vectors.append(vals)
        with self._lock: self._last_error = None
        return vectors

    def embed_documents(self, texts: Sequence[str], **_: Any) -> List[List[float]]:
        vals = [str(t or "") for t in texts]
        return [v for s in range(0, len(vals), self.batch_size) for v in self._embed(vals[s:s + self.batch_size], kind="document", timeout=self._batch_timeout)]

    def embed_query(self, text: str) -> List[float]:
        val = str(text or "")
        key = hashlib.sha256(val.encode("utf-8")).hexdigest()
        with self._lock:
            if (cached := self._query_cache.get(key)) is not None:
                self._query_cache.move_to_end(key)
                return list(cached)
        vec = self._embed([val], kind="query", timeout=self._query_timeout)[0]
        if self._query_cache_max:
            with self._lock:
                self._query_cache[key] = vec
                while len(self._query_cache) > self._query_cache_max: self._query_cache.popitem(last=False)
        return list(vec)

    def embed_text(self, text: str, dimensions: int | None = None) -> List[float]:
        if dimensions is not None and int(dimensions) != self.dimensions:
            raise EmbeddingProviderError("Sidecar embedding dimensions are fixed by the model")
        return self.embed_documents([text])[0]

    def status(self) -> dict[str, Any]:
        cooling = self._clock() < self._unavailable_until
        state = {"provider": "sidecar", "model_id": self.model_id, "dimensions": self.dimensions, "version": self.version, "contract_verified": self._contract_checked, "cooling_down": cooling, "last_error": self._last_error}
        if not cooling:
            try:
                self._check_contract()
                return {**state, "status": "ready", "contract_verified": True}
            except EmbeddingProviderError:
                state["last_error"] = self._last_error
        return {**state, "status": "unavailable"}

embedding_provider: BaseEmbeddingProvider = StableLocalEmbeddingProvider()
_SEMANTIC_PROVIDER: BaseEmbeddingProvider | None = None
_SEMANTIC_PROVIDER_KEY: tuple[str, ...] | None = None
_SEMANTIC_LOCK = threading.Lock()

class OpenAICompatibleDBEmbeddingProvider(BaseEmbeddingProvider):
    mode, version, batch_size = "external", "v2", 32

    def __init__(self, *, model_code: str, endpoint: str, api_key: str = "", encrypted_api_key: str | None = None, provider_name: str, provider_id: str = "", provider_type: str = "", base_url: str | None = None, approved_endpoint_patterns: Any = None, proxy_url: str | None = None, encrypted_proxy_url: str | None = None, data_region: str = "unknown", allowed_data_classification: str = "PUBLIC", no_training_confirmed: bool = False, retention_days: int | None = None, data_processing_agreement_ref: str | None = None, agreement_reviewed_at: str | None = None, dimensions: int = 1024, timeout_seconds: float = 8.0, security_gateway: Any | None = None) -> None:
        self.model_id, self.endpoint, self.base_url = model_code, endpoint, str(base_url or endpoint).rstrip("/")
        self._api_key, self._api_key_encrypted = api_key, encrypted_api_key
        self.provider_name, self.provider_id = provider_name, str(provider_id or "")
        self.provider_type = str(provider_type or "").strip().lower().replace("-", "_")
        self.approved_endpoint_patterns, self.safe_proxy_url, self.encrypted_proxy_url = approved_endpoint_patterns, proxy_url, encrypted_proxy_url
        self.data_region, self.allowed_data_classification = str(data_region or "unknown"), str(allowed_data_classification or "")
        self.no_training_confirmed, self.retention_days = bool(no_training_confirmed), retention_days
        self.data_processing_agreement_ref, self.agreement_reviewed_at = data_processing_agreement_ref, agreement_reviewed_at
        self.dimensions, self.timeout_seconds, self.security_gateway = dimensions, timeout_seconds, security_gateway

    def _apply_db_row(self, row: Sequence[Any]) -> None:
        prev_enc = self._api_key_encrypted
        self.provider_name = str(row[2] or "provider")
        self.provider_type = str(row[3] or "").strip().lower().replace("-", "_")
        self.base_url = str(row[4] or "").rstrip("/")
        self.endpoint = self.base_url if self.base_url.endswith("/embeddings") else f"{self.base_url}/embeddings"
        self._api_key_encrypted = row[5]
        self.safe_proxy_url = str(row[6]).strip() if row[6] else None
        self.encrypted_proxy_url = str(row[7]).strip() if row[7] else None
        self.approved_endpoint_patterns = row[8]
        self.data_region, self.allowed_data_classification = str(row[9] or "unknown"), str(row[10] or "")
        self.no_training_confirmed = bool(row[11])
        self.retention_days = int(row[12]) if row[12] is not None else None
        self.data_processing_agreement_ref = str(row[13]) if row[13] else None
        self.timeout_seconds = float(row[14] or self.timeout_seconds)
        self.agreement_reviewed_at = str(row[15]) if row[15] else None
        if prev_enc != self._api_key_encrypted: self._api_key = ""

    def _refresh_db_metadata(self) -> None:
        if not self.provider_id:
            raise EmbeddingProviderError("DB provider identity is missing", reason_code="AI_SECURITY_PROVIDER_METADATA_REQUIRED")
        try:
            from database.core import get_db_connection
            with get_db_connection() as conn:
                row = conn.execute(_DB_EMBEDDING_SELECT + "AND p.id = ? AND m.model_code = ? ORDER BY m.priority DESC, m.updated_at DESC LIMIT 1", (self.provider_id, self.model_id)).fetchone()
        except Exception:
            raise EmbeddingProviderError("DB provider authorization metadata is unavailable", reason_code="AI_SECURITY_PROVIDER_METADATA_UNAVAILABLE") from None
        if not row:
            raise EmbeddingProviderError("DB provider or embedding model is disabled", reason_code="AI_SECURITY_PROVIDER_DENIED")
        self._apply_db_row(row)

    def _authorization_headers(self) -> dict[str, str]:
        if not self._api_key and self._api_key_encrypted:
            try:
                from ai.security.crypto import decrypt_api_key
                self._api_key = str(decrypt_api_key(self._api_key_encrypted, provider_id=self.provider_id) or "")
            except Exception:
                raise EmbeddingProviderError("DB provider credentials are unavailable", reason_code="AI_SECURITY_PROVIDER_CREDENTIALS_UNAVAILABLE") from None
        headers = {"Content-Type": "application/json"}
        if self._api_key: headers["Authorization"] = f"Bearer {self._api_key}"
        return headers

    def _gateway(self) -> Any:
        if self.security_gateway is not None: return self.security_gateway
        from ai.security.gateway import ai_security_gateway
        return ai_security_gateway

    @staticmethod
    def _has_context_value(value: Any) -> bool:
        return isinstance(value, str) and bool(value.strip())

    def _assert_endpoint_allowed(self, target_url: str) -> None:
        try:
            from ai.services.model_catalog import _normalize_base_url, _provider_endpoint_patterns, _target_allowed
            base_url, _ = _normalize_base_url(self.base_url)
            patterns = _provider_endpoint_patterns(self.approved_endpoint_patterns, base_url, self.provider_type)
            if not _target_allowed(target_url, base_url, patterns): raise ValueError("endpoint target is not approved")
        except Exception:
            raise EmbeddingProviderError("DB provider endpoint is not approved", reason_code="AI_SECURITY_EGRESS_TARGET_DENIED") from None

    def _record_audit(self, *, tenant_id: str | None, user_id: str | None, task_id: str, model_id: str, decision: str, disposition: str, payload_bytes: int = 0, error_code: str | None = None, finding_categories: Sequence[str] = (), policy_version: str | None = None, classification: str = "INTERNAL") -> None:
        if not self._has_context_value(tenant_id):
            logger.warning("DB embedding egress blocked code=AI_SECURITY_TENANT_CONTEXT_REQUIRED")
            return
        if not policy_version:
            try: policy_version = str(self._gateway().effective_policy().policy_version)
            except Exception: policy_version = "unknown"
        try:
            from ai.security.security_service import record_security_event
            record_security_event(request_id=f"emb_{uuid.uuid4().hex[:20]}", tenant_id=str(tenant_id), user_id=user_id, policy_version=policy_version or "unknown", classification=classification, data_region=self.data_region, decision=decision, disposition=disposition, finding_categories=finding_categories, provider_id=self.provider_id, model_id=model_id, payload_bytes=payload_bytes, error_code=error_code)
        except Exception:
            logger.debug("Failed to save embedding security audit code=AI_SECURITY_AUDIT_WRITE_FAILED")

    def _prepare_request(self, *, target_url: str, texts: Sequence[str], tenant_id: str | None, task_id: str | None, user_id: str | None, model_id: str, request_body: Callable[[Sequence[str]], dict[str, Any]]) -> tuple[dict[str, Any], str | None, dict[str, str]]:
        def block(code: str, msg: str | None = None, *, findings: Sequence[str] = (), tid=tenant_id, uid=user_id, tsk=str(task_id or "")) -> None:
            self._record_audit(tenant_id=tid, user_id=uid, task_id=tsk, model_id=model_id, decision="BLOCK", disposition="blocked", error_code=str(code), finding_categories=findings)
            if msg: raise EmbeddingProviderError(msg)

        if not self._has_context_value(tenant_id):
            block("AI_SECURITY_TENANT_CONTEXT_REQUIRED", "External embedding requires an explicit tenant context", tid=None)
        if not self._has_context_value(task_id):
            block("AI_SECURITY_TASK_CONTEXT_REQUIRED", "External embedding requires an explicit task context", tsk="")
        if not self._has_context_value(user_id) and not str(task_id).startswith(("knowledge-ingestion-semantic:", "knowledge-reindex-semantic:")):
            block("AI_SECURITY_USER_CONTEXT_REQUIRED", "External embedding requires an actor context", uid=None)
        try:
            self._refresh_db_metadata()
        except Exception as exc:
            block(getattr(exc, "reason_code", None) or "AI_SECURITY_PROVIDER_METADATA_UNAVAILABLE")
            raise
        if not all((self.provider_id, self.provider_type, model_id, self.allowed_data_classification)) or self.data_region.strip().lower() in {"", "unknown", "unknown_region", "none"}:
            block("AI_SECURITY_PROVIDER_METADATA_REQUIRED", "DB provider security metadata is incomplete")
        try:
            self._assert_endpoint_allowed(target_url)
            proxy_url = resolve_provider_proxy_url(self.safe_proxy_url, self.encrypted_proxy_url, self.provider_id)
            assert_provider_proxy_allowed(proxy_url)
        except Exception as exc:
            block(getattr(exc, "reason_code", None) or getattr(exc, "code", None) or "AI_SECURITY_EGRESS_TARGET_DENIED")
            if isinstance(exc, EmbeddingProviderError): raise
            raise EmbeddingProviderError("DB provider proxy is not approved") from None
        try:
            secure = self._gateway().protect_embedding(
                list(texts), tenant_id=str(tenant_id), task_id=str(task_id), user_id=user_id, provider_type=self.provider_type,
                idempotency_key=f"{task_id}:{uuid.uuid4().hex[:12]}", provider_id=self.provider_id, model_id=model_id,
                data_classification="INTERNAL", data_region=self.data_region, provider_allowed_classification=self.allowed_data_classification,
                provider_no_training_confirmed=self.no_training_confirmed, provider_retention_days=self.retention_days,
                provider_data_processing_agreement_ref=self.data_processing_agreement_ref, provider_base_url=self.base_url,
                provider_agreement_reviewed_at=self.agreement_reviewed_at,
            )
        except Exception as exc:
            block(getattr(exc, "reason_code", None) or "AI_SECURITY_EGRESS_DENIED", findings=[getattr(i, "category", "") for i in (getattr(exc, "findings", None) or [])])
            raise
        body = request_body(secure.texts)
        try: payload_bytes = len(json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))
        except Exception: payload_bytes = 0
        meta = getattr(secure, "metadata", {}) or {}
        self._record_audit(tenant_id=tenant_id, user_id=user_id, task_id=str(task_id), model_id=model_id, decision=str(getattr(getattr(secure, "action", None), "value", "ALLOW")).upper(), disposition="sent", payload_bytes=payload_bytes, finding_categories=meta.get("finding_categories", ()), policy_version=meta.get("policy_version"), classification=str(meta.get("classification") or "INTERNAL"))
        try: headers = self._authorization_headers()
        except EmbeddingProviderError as exc:
            block(exc.reason_code)
            raise
        return body, proxy_url, headers

    def _post_secure_json(self, *, target_url: str, texts: Sequence[str], tenant_id: str | None, task_id: str | None, user_id: str | None, model_id: str, request_body: Callable[[Sequence[str]], dict[str, Any]], timeout_seconds: float | None = None) -> dict[str, Any]:
        body, proxy_url, headers = self._prepare_request(target_url=target_url, texts=texts, tenant_id=tenant_id, task_id=task_id, user_id=user_id, model_id=model_id, request_body=request_body)
        import httpx
        try:
            with httpx.Client(timeout=timeout_seconds or self.timeout_seconds, proxy=proxy_url or None, trust_env=False) as client:
                resp = client.post(target_url, headers=headers, json=body)
        except Exception:
            raise EmbeddingProviderError("DB provider request failed") from None
        if resp.status_code != 200: raise EmbeddingProviderError(f"DB provider HTTP {resp.status_code}")
        try: res = resp.json()
        except Exception: raise EmbeddingProviderError("DB provider returned invalid JSON") from None
        if not isinstance(res, dict): raise EmbeddingProviderError("DB provider returned an invalid response")
        return res

    def status(self) -> dict[str, Any]:
        return {"provider": "db_openai_compatible", "provider_name": self.provider_name, "model": self.model_id, "dimensions": self.dimensions, "available": True, "status": "ready"}

    def embed_documents(self, texts: Sequence[str], *, tenant_id: str | None = None, task_id: str | None = None, user_id: str | None = None, **_: Any) -> List[List[float]]:
        items = [str(t or "")[:4000] for t in texts]
        if not items: return []
        vectors: List[List[float]] = []
        for i in range(0, len(items), self.batch_size):
            batch = items[i:i + self.batch_size]
            resp = self._post_secure_json(target_url=self.endpoint, texts=batch, tenant_id=tenant_id, task_id=task_id, user_id=user_id, model_id=self.model_id, request_body=lambda st: {"model": self.model_id, "input": list(st)})
            data = resp.get("data") or []
            if not isinstance(data, list) or len(data) != len(batch):
                raise EmbeddingProviderError("DB embedding batch size mismatch")
            for obj in data:
                vec = [float(x) for x in (obj.get("embedding") or [])] if isinstance(obj, dict) else []
                if vec and len(vec) != self.dimensions:
                    raise EmbeddingProviderError("DB embedding dimensions do not match the configured contract")
                vectors.append(vec)
        return vectors

    def embed_query(self, text: str, *, tenant_id: str | None = None, task_id: str | None = None, user_id: str | None = None) -> List[float]:
        vecs = self.embed_documents([str(text or "")[:4000]], tenant_id=tenant_id, task_id=task_id, user_id=user_id)
        return vecs[0] if vecs else []

    def embed_text(self, text: str, dimensions: int | None = None, *, tenant_id: str | None = None, task_id: str | None = None, user_id: str | None = None) -> List[float]:
        if dimensions is not None and int(dimensions) != self.dimensions:
            raise EmbeddingProviderError("DB embedding dimensions are fixed by the model")
        return self.embed_query(text, tenant_id=tenant_id, task_id=task_id, user_id=user_id)

def _load_db_embedding_provider() -> OpenAICompatibleDBEmbeddingProvider | None:
    try:
        from database.core import get_db_connection
        with get_db_connection() as conn:
            row = conn.execute(_DB_EMBEDDING_SELECT + "ORDER BY m.priority DESC, m.updated_at DESC LIMIT 1").fetchone()
        if not row or not row[0] or not row[4]: return None
        base_url = str(row[4]).rstrip("/")
        return OpenAICompatibleDBEmbeddingProvider(
            model_code=str(row[0]), endpoint=base_url if base_url.endswith("/embeddings") else f"{base_url}/embeddings",
            encrypted_api_key=str(row[5]) if row[5] else None, provider_name=str(row[2] or "provider"),
            provider_id=str(row[1]), provider_type=str(row[3] or ""), base_url=base_url,
            proxy_url=str(row[6]).strip() if row[6] else None, encrypted_proxy_url=str(row[7]).strip() if row[7] else None,
            approved_endpoint_patterns=row[8], data_region=str(row[9] or "unknown"),
            allowed_data_classification=str(row[10] or ""), no_training_confirmed=bool(row[11]),
            retention_days=int(row[12]) if row[12] is not None else None,
            data_processing_agreement_ref=str(row[13]) if row[13] else None,
            agreement_reviewed_at=str(row[15]) if row[15] else None, timeout_seconds=float(row[14] or 8.0),
        )
    except Exception:
        return None

def semantic_embedding_provider() -> BaseEmbeddingProvider | None:
    global _SEMANTIC_PROVIDER, _SEMANTIC_PROVIDER_KEY
    kind = str(os.environ.get("AI_SEMANTIC_EMBEDDING_PROVIDER", "none") or "none").strip().lower()
    if kind in {"", "none", "off", "disabled"}: return None
    if kind == "auto": return _load_db_embedding_provider()
    if kind != "sidecar":
        raise EmbeddingProviderError("AI_SEMANTIC_EMBEDDING_PROVIDER must be 'auto', 'none', 'off', or 'sidecar'")
    key = tuple(str(os.environ.get(n, "")) for n in ("AI_EMBEDDING_SIDECAR_URL", "AI_SEMANTIC_EMBEDDING_MODEL", "AI_SEMANTIC_EMBEDDING_DIMENSIONS", "AI_SEMANTIC_EMBEDDING_VERSION", "AI_EMBEDDING_SIDECAR_TOKEN", "AI_EMBEDDING_ALLOWED_HOSTS"))
    with _SEMANTIC_LOCK:
        if _SEMANTIC_PROVIDER is None or _SEMANTIC_PROVIDER_KEY != key:
            _SEMANTIC_PROVIDER, _SEMANTIC_PROVIDER_KEY = SidecarEmbeddingProvider(), key
        return _SEMANTIC_PROVIDER

def semantic_embedding_status() -> dict[str, Any]:
    try: provider = semantic_embedding_provider()
    except EmbeddingProviderError: return {"provider": "invalid", "status": "misconfigured"}
    if provider is None: return {"provider": "none", "status": "disabled"}
    st = getattr(provider, "status", None)
    return st() if callable(st) else {"provider": type(provider).__name__, "status": "unknown"}

def rerank_documents(query: str, documents: Sequence[str], *, top_n: int | None = None, model: str | None = None, timeout_seconds: float = 5.0, tenant_id: str | None = None, user_id: str | None = None, task_id: str | None = None) -> list[dict[str, Any]] | None:
    if not query or len(documents) < 2 or str(os.environ.get("AI_RERANKER_ENABLED", "true")).strip().lower() in {"0", "false", "off", "disabled"}:
        return None
    provider = _load_db_embedding_provider()
    if provider is None: return None
    rerank_url = (provider.endpoint[:-len("/embeddings")] if provider.endpoint.endswith("/embeddings") else provider.base_url.rstrip("/")) + "/rerank"
    rerank_model = str(model or os.environ.get("AI_RERANKER_MODEL") or "BAAI/bge-reranker-v2-m3").strip()
    bounded_top_n = min(int(top_n), len(documents)) if top_n is not None and top_n > 0 else None
    try:
        resp = provider._post_secure_json(
            target_url=rerank_url, texts=[str(query)[:1000], *[str(d or "")[:2000] for d in documents]],
            tenant_id=tenant_id, task_id=task_id, user_id=user_id, model_id=rerank_model, timeout_seconds=timeout_seconds,
            request_body=lambda st: {"model": rerank_model, "query": st[0], "documents": list(st[1:]), **({"top_n": bounded_top_n} if bounded_top_n is not None else {})},
        )
        results = resp.get("results")
        if not isinstance(results, list) or not results: return None
        ranked = [{"index": int(i["index"]), "relevance_score": float(i.get("relevance_score") or 0.0)} for i in results if isinstance(i, dict) and isinstance(i.get("index"), int)]
        ranked.sort(key=lambda x: x["relevance_score"], reverse=True)
        return ranked or None
    except Exception:
        return None

_EMBEDDING_IDEMPOTENCY_CACHE: dict[str, list[float]] = {}
_EMBEDDING_IDEMPOTENCY_CACHE_MAX = 4096

def embedding_contract(provider: BaseEmbeddingProvider | None = None) -> EmbeddingContract:
    return (provider or embedding_provider).contract()

def embedding_metadata() -> dict[str, object]:
    c = embedding_contract()
    return {"embedding_model": c.model_id, "embedding_dimensions": c.dimensions, "embedding_version": c.version, "embedding_mode": c.mode, "embedding_contract_version": c.contract_version}

def assert_embedding_compatible(document_vectors: Iterable[Sequence[float]], *, expected_dimensions: int | None = None, allow_empty: bool = True) -> None:
    expected = int(expected_dimensions or getattr(embedding_provider, "dimensions", 0) or 0)
    if expected <= 0: raise EmbeddingProviderError("Embedding dimensions must be positive")
    for vec in document_vectors:
        if not vec and not allow_empty: raise EmbeddingProviderError("Empty embedding vector is not allowed")
        if vec and len(vec) != expected: raise EmbeddingProviderError(f"Embedding dimension mismatch: expected {expected}, got {len(vec)}")

def assert_pgvector_column_compatible(cursor: Any, *, table: str = "ai_document_chunk", column: str = "embedding", expected_dimensions: int | None = None) -> None:
    expected = int(expected_dimensions or getattr(embedding_provider, "dimensions", 0) or 0)
    if expected <= 0: raise EmbeddingProviderError("Embedding dimensions must be positive")
    try:
        cursor.execute("SELECT format_type(a.atttypid, a.atttypmod) FROM pg_attribute a JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = current_schema() AND c.relname = ? AND a.attname = ? AND NOT a.attisdropped", (table, column))
        row = cursor.fetchone()
    except Exception as exc:
        raise EmbeddingProviderError("Unable to inspect pgvector column contract") from exc
    m = re.search(r"\bvector\((\d+)\)", str((row or [""])[0] or "").lower())
    if m and int(m.group(1)) != expected:
        raise EmbeddingProviderError(f"pgvector column dimension mismatch: expected {expected}, got {m.group(1)}")

def embed_documents_batch(texts: Sequence[str], *, provider: BaseEmbeddingProvider | None = None, tenant_id: str = "tenant-default", task_id: str = "knowledge-ingestion", user_id: str | None = None, batch_size: int | None = None, max_retries: int = 2, rate_limit_per_second: float = 0.0, idempotency_namespace: str = "default", sleep_fn: Callable[[float], None] = time.sleep, cache: dict[str, list[float]] | None = None) -> List[List[float]]:
    active, values = provider or embedding_provider, [str(t or "") for t in texts]
    if not values: return []
    if any(not v.strip() for v in values): raise EmbeddingProviderError("Embedding input must not be empty")
    size = int(batch_size or getattr(active, "batch_size", 32) or 32)
    if size <= 0: raise EmbeddingProviderError("batch_size must be positive")
    retries, interval = max(0, int(max_retries)), (1.0 / float(rate_limit_per_second) if rate_limit_per_second > 0 else 0.0)
    idem = cache if cache is not None else _EMBEDDING_IDEMPOTENCY_CACHE
    contract = embedding_contract(active)
    result: list[list[float] | None] = [None] * len(values)
    last_req_at = 0.0
    key_for = lambda t: f"{idempotency_namespace}:{contract.contract_version}:{hashlib.sha256(t.encode('utf-8')).hexdigest()}"
    for start in range(0, len(values), size):
        idxs = list(range(start, min(start + size, len(values))))
        missing = [i for i in idxs if key_for(values[i]) not in idem]
        if missing:
            req_texts = [values[i] for i in missing]
            vectors, last_err, ok = None, None, False
            for attempt in range(retries + 1):
                if interval and last_req_at and (elapsed := time.monotonic() - last_req_at) < interval:
                    sleep_fn(interval - elapsed)
                try:
                    vectors = [list(v) for v in active.embed_documents(req_texts, tenant_id=tenant_id, task_id=task_id, user_id=user_id, idempotency_key=f"{idempotency_namespace}:{start}")]
                    last_req_at = time.monotonic()
                    if len(vectors) != len(req_texts): raise EmbeddingProviderError("Embedding provider returned an unexpected batch size")
                    assert_embedding_compatible(vectors, expected_dimensions=contract.dimensions, allow_empty=False)
                    ok = True
                    break
                except Exception as exc:
                    last_err = exc
                    is_non_retryable = exc.__class__.__name__ == "SecurityBlocked" or (isinstance(exc, EmbeddingProviderError) and ("dimension mismatch" in str(exc).lower() or "empty embedding" in str(exc).lower()))
                    if is_non_retryable or attempt >= retries: break
                    sleep_fn(min(0.5 * (2 ** attempt), 2.0))
            if not ok or vectors is None:
                if last_err is not None and (last_err.__class__.__name__ == "SecurityBlocked" or (isinstance(last_err, EmbeddingProviderError) and ("dimension mismatch" in str(last_err).lower() or "empty embedding" in str(last_err).lower()))):
                    raise last_err
                raise EmbeddingProviderError(f"Embedding batch failed after {retries + 1} attempts") from last_err
            for i, vec in zip(missing, vectors):
                idem[key_for(values[i])] = vec
                if len(idem) > _EMBEDDING_IDEMPOTENCY_CACHE_MAX: idem.pop(next(iter(idem)))
        for i in idxs: result[i] = list(idem[key_for(values[i])])
    return [v for v in result if v is not None]
