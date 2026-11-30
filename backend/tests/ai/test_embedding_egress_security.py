from __future__ import annotations

import json

import httpx
import pytest

from ai.providers import embedding as embedding_module
from ai.security.gateway import AISecurityGateway, SecurityBlocked, SecurityPolicy
from ai.security.provider_proxy import ProviderProxySecurityError
from core.config import settings


class _FakeResponse:
    def __init__(self, body):
        self.status_code = 200
        self._body = body

    def json(self):
        return self._body


class _HTTPRecorder:
    instances = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.calls = []
        self.closed = False
        self.instances.append(self)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        self.closed = True
        return False

    def post(self, url, *, headers, json):
        self.calls.append({"url": url, "headers": headers, "body": json})
        if "input" in json:
            body = {"data": [{"embedding": [0.25, 0.75]} for _ in json["input"]]}
        else:
            body = {
                "results": [
                    {"index": index, "relevance_score": 1.0 - index / 10}
                    for index, _ in enumerate(json.get("documents") or [])
                ]
            }
        return _FakeResponse(body)


class _Cursor:
    def __init__(self, row):
        self.row = row

    def execute(self, *_args, **_kwargs):
        return self

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, row):
        self.cursor = _Cursor(row)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, *_args, **_kwargs):
        return self.cursor


def _provider(*, gateway=None, base_url="https://api.allowed.test/v1", patterns=None):
    base = base_url.rstrip("/")
    endpoint = base if base.endswith("/embeddings") else f"{base}/embeddings"
    return embedding_module.OpenAICompatibleDBEmbeddingProvider(
        model_code="embedding-model-db",
        endpoint=endpoint,
        api_key="mock-api-key",
        provider_name="mock-provider",
        provider_id="provider-db-1",
        provider_type="openai_compatible",
        base_url=base,
        approved_endpoint_patterns=patterns or [base],
        proxy_url="http://proxy.allowed.test:8080",
        encrypted_proxy_url="encrypted-proxy-value",
        data_region="cn",
        allowed_data_classification="INTERNAL",
        no_training_confirmed=True,
        retention_days=0,
        data_processing_agreement_ref="dpa-review-1",
        agreement_reviewed_at="2025-01-01",
        dimensions=2,
        security_gateway=gateway,
    )


def _gateway(*, allowed=True):
    return AISecurityGateway(
        policy=SecurityPolicy(
            external_ai_enabled=allowed,
            allowed_provider_types=("openai_compatible",),
            allowed_data_regions=("cn",),
            allowed_classifications=("PUBLIC", "INTERNAL"),
        )
    )


@pytest.fixture(autouse=True)
def _mock_provider_transport(monkeypatch):
    _HTTPRecorder.instances = []
    monkeypatch.setattr(httpx, "Client", _HTTPRecorder)
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "api.allowed.test,proxy.allowed.test")
    current_metadata = (
        "embedding-model-db", "provider-db-1", "mock-provider", "openai_compatible",
        "https://api.allowed.test/v1", "encrypted-api-key",
        "http://proxy.allowed.test:8080", "encrypted-proxy-value",
        '["https://api.allowed.test/v1"]', "cn", "INTERNAL", 1, 0,
        "dpa-review-1", 4, "2025-01-01",
    )
    monkeypatch.setattr("database.core.get_db_connection", lambda: _Connection(current_metadata))
    monkeypatch.setattr("ai.security.crypto.decrypt_api_key", lambda *_args, **_kwargs: "mock-api-key")
    monkeypatch.setattr(
        embedding_module,
        "resolve_provider_proxy_url",
        lambda safe, encrypted, provider_id: safe,
    )
    monkeypatch.setattr(embedding_module, "assert_provider_proxy_allowed", lambda _url: None)
    return _HTTPRecorder


def test_db_embedding_provider_loads_policy_metadata_and_safe_proxy_summary(monkeypatch):
    row = (
        "embedding-model-db", "provider-db-1", "mock-provider", "openai_compatible",
        "https://api.allowed.test/v1", "encrypted-api-key",
        "http://proxy.allowed.test:8080", "encrypted-proxy-value",
        '["https://api.allowed.test/v1"]', "cn", "INTERNAL", 1, 0,
        "dpa-review-1", 4, "2025-01-01",
    )
    monkeypatch.setattr(
        "database.core.get_db_connection",
        lambda: _Connection(row),
    )
    provider = embedding_module._load_db_embedding_provider()

    assert provider is not None
    assert provider.provider_id == "provider-db-1"
    assert provider.provider_type == "openai_compatible"
    assert provider.model_id == "embedding-model-db"
    assert provider.data_region == "cn"
    assert provider.allowed_data_classification == "INTERNAL"
    assert provider.no_training_confirmed is True
    assert provider.retention_days == 0
    assert provider.data_processing_agreement_ref == "dpa-review-1"
    assert provider.agreement_reviewed_at == "2025-01-01"
    assert provider.safe_proxy_url == "http://proxy.allowed.test:8080"
    assert "@" not in provider.safe_proxy_url
    assert provider.encrypted_proxy_url == "encrypted-proxy-value"
    assert provider._api_key == ""
    assert provider._api_key_encrypted == "encrypted-api-key"


def test_db_embedding_policy_denial_creates_no_http_client():
    provider = _provider(gateway=_gateway(allowed=False))

    with pytest.raises(SecurityBlocked):
        provider.embed_documents(
            ["knowledge text"], tenant_id="tenant-1", task_id="ingest-1", user_id="user-1",
        )

    assert _HTTPRecorder.instances == []


def test_db_embedding_without_tenant_context_creates_no_http_client():
    provider = _provider(gateway=_gateway())

    with pytest.raises(embedding_module.EmbeddingProviderError, match="tenant context"):
        provider.embed_documents(["knowledge text"], tenant_id=None, task_id="ingest-1")

    assert _HTTPRecorder.instances == []


def test_user_context_is_required_except_for_semantic_ingestion_jobs():
    provider = _provider(gateway=_gateway())

    with pytest.raises(embedding_module.EmbeddingProviderError, match="actor context"):
        provider.embed_query(
            "knowledge query", tenant_id="tenant-1", task_id="rag-semantic-query", user_id=None,
        )
    assert _HTTPRecorder.instances == []

    provider.embed_documents(
        ["background knowledge chunk"],
        tenant_id="tenant-1",
        task_id="knowledge-ingestion-semantic:doc-1",
        user_id=None,
    )
    assert len(_HTTPRecorder.instances) == 1
    assert len(provider._gateway().embedding_audit_events()) == 1
    assert provider._gateway().embedding_audit_events()[0]["task_id"] == "knowledge-ingestion-semantic:doc-1"


def test_db_embedding_disallowed_host_creates_no_http_client(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "different.allowed.test")
    provider = _provider(
        gateway=_gateway(),
        base_url="https://api.disallowed.test/v1",
        patterns=["https://api.disallowed.test/v1"],
    )
    provider._refresh_db_metadata = lambda: None

    with pytest.raises(embedding_module.EmbeddingProviderError, match="endpoint is not approved"):
        provider.embed_documents(
            ["knowledge text"], tenant_id="tenant-1", task_id="ingest-1", user_id="user-1",
        )

    assert _HTTPRecorder.instances == []


def test_db_provider_revocation_is_rechecked_before_every_request(monkeypatch):
    provider = _provider(gateway=_gateway())
    monkeypatch.setattr("database.core.get_db_connection", lambda: _Connection(None))

    with pytest.raises(embedding_module.EmbeddingProviderError, match="disabled"):
        provider.embed_documents(
            ["knowledge text"], tenant_id="tenant-1", task_id="ingest-1", user_id="user-1",
        )

    assert _HTTPRecorder.instances == []


def test_embedding_and_rerank_proxy_denials_create_no_http_client(monkeypatch):
    proxy_checks = []
    audit_events = []
    monkeypatch.setattr("ai.security.security_service.record_security_event", lambda **kwargs: audit_events.append(kwargs))

    def _deny_proxy(proxy_url):
        proxy_checks.append(proxy_url)
        raise ProviderProxySecurityError("proxy denied")

    monkeypatch.setattr(embedding_module, "assert_provider_proxy_allowed", _deny_proxy)
    provider = _provider(gateway=_gateway())

    with pytest.raises(embedding_module.EmbeddingProviderError, match="proxy is not approved"):
        provider.embed_documents(
            ["knowledge text"], tenant_id="tenant-1", task_id="ingest-1", user_id="user-1",
        )

    monkeypatch.setattr(embedding_module, "_load_db_embedding_provider", lambda: provider)
    ranked = embedding_module.rerank_documents(
        "query",
        ["document A", "document B"],
        tenant_id="tenant-1",
        user_id="user-1",
        task_id="rag-semantic-rerank",
    )

    assert ranked is None
    assert proxy_checks == ["http://proxy.allowed.test:8080", "http://proxy.allowed.test:8080"]
    assert len(audit_events) == 2
    assert all(event["error_code"] == "AI_PROVIDER_PROXY_BLOCKED" for event in audit_events)
    assert _HTTPRecorder.instances == []


def test_db_embedding_sends_only_gateway_protected_text(monkeypatch):
    events = []
    proxy_inputs = []
    monkeypatch.setattr("ai.security.security_service.record_security_event", lambda **kwargs: events.append(kwargs))
    monkeypatch.setattr(
        embedding_module,
        "resolve_provider_proxy_url",
        lambda safe, encrypted, provider_id: proxy_inputs.append((safe, encrypted, provider_id)) or None,
    )
    gateway = _gateway()
    protect_embedding = gateway.protect_embedding
    policy_inputs = {}

    def _record_policy_inputs(*args, **kwargs):
        policy_inputs.update(kwargs)
        return protect_embedding(*args, **kwargs)

    gateway.protect_embedding = _record_policy_inputs
    provider = _provider(gateway=gateway)

    vectors = provider.embed_documents(
        ["Check route for 192.0.2.17"],
        tenant_id="tenant-1",
        task_id="rag-index-1",
        user_id="user-1",
    )

    sent = _HTTPRecorder.instances[0].calls[0]["body"]
    assert vectors == [[0.25, 0.75]]
    assert "192.0.2.17" not in json.dumps(sent)
    assert len(gateway.embedding_audit_events()) == 1
    assert events[0]["provider_id"] == "provider-db-1"
    assert events[0]["model_id"] == "embedding-model-db"
    assert events[0]["tenant_id"] == "tenant-1"
    assert events[0]["classification"] == "INTERNAL"
    assert events[0]["disposition"] == "sent"
    assert policy_inputs["provider_id"] == "provider-db-1"
    assert policy_inputs["provider_type"] == "openai_compatible"
    assert policy_inputs["model_id"] == "embedding-model-db"
    assert policy_inputs["data_region"] == "cn"
    assert policy_inputs["provider_allowed_classification"] == "INTERNAL"
    assert policy_inputs["provider_no_training_confirmed"] is True
    assert policy_inputs["provider_retention_days"] == 0
    assert policy_inputs["provider_data_processing_agreement_ref"] == "dpa-review-1"
    assert policy_inputs["provider_base_url"] == "https://api.allowed.test/v1"
    assert policy_inputs["provider_agreement_reviewed_at"] == "2025-01-01"
    assert policy_inputs["user_id"] == "user-1"
    assert proxy_inputs == [(
        "http://proxy.allowed.test:8080", "encrypted-proxy-value", "provider-db-1",
    )]


def test_db_embedding_unknown_region_is_blocked_before_http(monkeypatch):
    provider = _provider(gateway=_gateway())
    current_metadata = [
        "embedding-model-db", "provider-db-1", "mock-provider", "openai_compatible",
        "https://api.allowed.test/v1", "encrypted-api-key",
        "http://proxy.allowed.test:8080", "encrypted-proxy-value",
        '["https://api.allowed.test/v1"]', "unknown", "INTERNAL", 1, 0,
        "dpa-review-1", 4, "2025-01-01",
    ]
    monkeypatch.setattr(
        "database.core.get_db_connection",
        lambda: _Connection(tuple(current_metadata)),
    )

    with pytest.raises(embedding_module.EmbeddingProviderError, match="metadata is incomplete"):
        provider.embed_documents(
            ["knowledge text"], tenant_id="tenant-1", task_id="ingest-1", user_id="user-1",
        )

    assert _HTTPRecorder.instances == []


def test_db_embedding_missing_review_timestamp_is_blocked_before_transport(monkeypatch):
    provider = _provider(gateway=_gateway())
    metadata_without_review = (
        "embedding-model-db", "provider-db-1", "mock-provider", "openai_compatible",
        "https://api.allowed.test/v1", "encrypted-api-key",
        "http://proxy.allowed.test:8080", "encrypted-proxy-value",
        '["https://api.allowed.test/v1"]', "cn", "INTERNAL", 1, 0,
        "dpa-review-1", 4, None,
    )
    monkeypatch.setattr(
        "database.core.get_db_connection",
        lambda: _Connection(metadata_without_review),
    )

    with pytest.raises(SecurityBlocked) as exc:
        provider.embed_documents(
            ["internal knowledge text"],
            tenant_id="tenant-1",
            task_id="ingest-1",
            user_id="user-1",
        )

    assert exc.value.reason_code == "AI_SECURITY_PROVIDER_ASSURANCE_REQUIRED"
    assert _HTTPRecorder.instances == []


def test_plain_knowledge_is_internal_and_blocked_by_public_only_provider(monkeypatch):
    public_only_metadata = (
        "embedding-model-db", "provider-db-1", "mock-provider", "openai_compatible",
        "https://api.allowed.test/v1", "encrypted-api-key",
        "http://proxy.allowed.test:8080", "encrypted-proxy-value",
        '["https://api.allowed.test/v1"]', "cn", "PUBLIC", 1, 0,
        "dpa-review-1", 4, "2025-01-01",
    )
    monkeypatch.setattr(
        "database.core.get_db_connection",
        lambda: _Connection(public_only_metadata),
    )
    provider = _provider(gateway=_gateway())

    with pytest.raises(SecurityBlocked):
        provider.embed_documents(
            ["Ordinary network operations knowledge without identifiers."],
            tenant_id="tenant-1",
            task_id="ingest-1",
            user_id="user-1",
        )

    assert _HTTPRecorder.instances == []


def test_rerank_policy_denial_protects_query_and_documents_before_http(monkeypatch):
    provider = _provider(gateway=_gateway(allowed=False))
    monkeypatch.setattr(embedding_module, "_load_db_embedding_provider", lambda: provider)

    ranked = embedding_module.rerank_documents(
        "query 192.0.2.20",
        ["document 192.0.2.21", "document 192.0.2.22"],
        tenant_id="tenant-1",
        user_id="user-1",
        task_id="rag-rerank-1",
    )

    assert ranked is None
    assert _HTTPRecorder.instances == []


def test_rerank_sends_protected_query_and_documents_and_audits_actual_model(monkeypatch):
    events = []
    monkeypatch.setattr("ai.security.security_service.record_security_event", lambda **kwargs: events.append(kwargs))
    monkeypatch.setenv("AI_RERANKER_MODEL", "rerank-model-from-config")
    gateway = _gateway()
    provider = _provider(gateway=gateway)
    monkeypatch.setattr(embedding_module, "_load_db_embedding_provider", lambda: provider)

    ranked = embedding_module.rerank_documents(
        "query 192.0.2.20",
        ["document 192.0.2.21", "document 192.0.2.22"],
        top_n=2,
        tenant_id="tenant-1",
        user_id="user-1",
        task_id="rag-rerank-1",
    )

    sent = _HTTPRecorder.instances[0].calls[0]["body"]
    assert ranked is not None and [item["index"] for item in ranked] == [0, 1]
    assert "192.0.2.20" not in json.dumps(sent)
    assert "192.0.2.21" not in json.dumps(sent)
    assert "192.0.2.22" not in json.dumps(sent)
    assert sent["model"] == "rerank-model-from-config"
    assert len(gateway.embedding_audit_events()) == 1
    audit = gateway.embedding_audit_events()[0]
    assert audit["input_count"] == 3
    assert events[0]["model_id"] == "rerank-model-from-config"
    assert events[0]["tenant_id"] == "tenant-1"
    assert events[0]["disposition"] == "sent"
