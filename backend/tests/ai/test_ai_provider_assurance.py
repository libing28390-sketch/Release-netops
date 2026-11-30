from __future__ import annotations

import pytest

from ai.gateway.llm_gateway import LLMGateway
from ai.security.gateway import AISecurityGateway, SecurityBlocked, SecurityPolicy


def _gateway(*, classifications=("PUBLIC", "INTERNAL", "CONFIDENTIAL")) -> AISecurityGateway:
    return AISecurityGateway(
        policy=SecurityPolicy(
            external_ai_enabled=True,
            allowed_provider_types=("deepseek", "local", "ollama"),
            allowed_classifications=classifications,
            allowed_data_regions=("unknown", "cn", "global"),
            identifiers_must_be_tokenized=False,
        )
    )


def _assurance(**updates):
    values = {
        "provider_no_training_confirmed": True,
        "provider_retention_days": 30,
        "provider_data_processing_agreement_ref": "dpa-2026-001",
        "provider_agreement_reviewed_at": "2025-01-01",
    }
    values.update(updates)
    return values


def _protect_internal(
    gateway: AISecurityGateway,
    *,
    provider_type: str = "deepseek",
    base_url: str = "https://api.provider.example/v1",
    **assurance,
):
    return gateway.protect(
        [{"role": "user", "content": "请说明园区交换机的 VLAN 规划"}],
        provider_type=provider_type,
        data_classification="INTERNAL",
        data_region="cn",
        provider_allowed_classification="INTERNAL",
        provider_base_url=base_url,
        **assurance,
    )


def test_internal_remote_requires_supplier_assurance() -> None:
    gateway = _gateway()
    payload = _protect_internal(gateway, **_assurance())
    assert payload.metadata["classification"] == "INTERNAL"

    with pytest.raises(SecurityBlocked) as exc:
        _protect_internal(gateway)
    assert exc.value.reason_code == "AI_SECURITY_PROVIDER_ASSURANCE_REQUIRED"


@pytest.mark.parametrize(
    "overrides",
    [
        {"provider_no_training_confirmed": False},
        {"provider_no_training_confirmed": 1},
        {"provider_retention_days": None},
        {"provider_retention_days": True},
        {"provider_retention_days": "0"},
        {"provider_retention_days": -1},
        {"provider_retention_days": 3651},
        {"provider_data_processing_agreement_ref": None},
        {"provider_data_processing_agreement_ref": "   "},
        {"provider_agreement_reviewed_at": None},
        {"provider_agreement_reviewed_at": "not-an-iso-date"},
        {"provider_agreement_reviewed_at": "2099-01-01T00:00:00Z"},
    ],
)
def test_internal_remote_rejects_missing_or_invalid_assurance(overrides) -> None:
    gateway = _gateway()
    with pytest.raises(SecurityBlocked) as exc:
        _protect_internal(gateway, **_assurance(**overrides))
    assert exc.value.reason_code == "AI_SECURITY_PROVIDER_ASSURANCE_REQUIRED"


@pytest.mark.parametrize("retention_days", [0, 3650])
def test_internal_remote_accepts_retention_boundaries_and_old_review(retention_days: int) -> None:
    gateway = _gateway()
    payload = _protect_internal(
        gateway,
        **_assurance(
            provider_retention_days=retention_days,
            provider_agreement_reviewed_at="2000-01-01",
        ),
    )
    assert payload.metadata["classification"] == "INTERNAL"


@pytest.mark.parametrize(
    "base_url",
    [
        "http://127.0.0.1:11434",
        "http://10.12.0.5:11434",
        "http://[::1]:11434",
        "http://embedding.local:11434",
        "http://ollama.internal:11434",
        "http://localhost:11434",
    ],
)
def test_private_local_provider_endpoint_bypasses_assurance(base_url: str) -> None:
    gateway = _gateway()
    payload = _protect_internal(gateway, provider_type="ollama", base_url=base_url)
    assert payload.metadata["classification"] == "INTERNAL"


def test_cloud_provider_is_remote_even_when_base_url_is_private() -> None:
    gateway = _gateway()
    with pytest.raises(SecurityBlocked) as exc:
        _protect_internal(
            gateway,
            provider_type="deepseek",
            base_url="http://127.0.0.1:11434",
        )
    assert exc.value.reason_code == "AI_SECURITY_PROVIDER_ASSURANCE_REQUIRED"


def test_local_provider_with_public_endpoint_requires_assurance() -> None:
    gateway = _gateway()
    with pytest.raises(SecurityBlocked) as exc:
        _protect_internal(
            gateway,
            provider_type="local",
            base_url="https://models.example.net/v1",
        )
    assert exc.value.reason_code == "AI_SECURITY_PROVIDER_ASSURANCE_REQUIRED"


def test_public_cloud_data_does_not_require_supplier_assurance() -> None:
    gateway = _gateway()
    payload = gateway.protect(
        [{"role": "user", "content": "Explain a general networking concept"}],
        provider_type="deepseek",
        data_classification="PUBLIC",
        data_region="cn",
        provider_allowed_classification="INTERNAL",
        provider_base_url="https://api.provider.example/v1",
    )
    assert payload.metadata["classification"] == "PUBLIC"


def test_embedding_uses_the_same_assurance_gate() -> None:
    gateway = _gateway()
    with pytest.raises(SecurityBlocked) as exc:
        gateway.protect_embedding(
            ["internal knowledge for semantic indexing"],
            provider_type="deepseek",
            data_classification="INTERNAL",
            data_region="cn",
            provider_allowed_classification="INTERNAL",
            provider_base_url="https://api.provider.example/v1",
            **_assurance(provider_no_training_confirmed=False),
        )
    assert exc.value.reason_code == "AI_SECURITY_PROVIDER_ASSURANCE_REQUIRED"


def test_unconfigured_external_embedding_adapter_fails_closed() -> None:
    from ai.providers.embedding import ExternalEmbeddingProvider

    sent = []
    provider = ExternalEmbeddingProvider(
        lambda texts, _metadata: sent.append(list(texts)) or [[0.0, 1.0] for _ in texts],
        model_id="managed-embedding",
        dimensions=2,
        provider_type="deepseek",
        security_gateway=_gateway(),
    )

    with pytest.raises(SecurityBlocked) as exc:
        provider.embed_documents(["internal knowledge text"])

    assert exc.value.reason_code == "AI_SECURITY_PROVIDER_ASSURANCE_REQUIRED"
    assert sent == []


def test_llm_model_details_pass_provider_endpoint_and_reviewed_at(monkeypatch) -> None:
    from ai.gateway import llm_gateway as llm_gateway_module

    class Cursor:
        def execute(self, *_args, **_kwargs):
            return self

        def fetchone(self):
            return (
                "model-1", "provider-1", "model-code", 0.0, 256, 1,
                "deepseek", "chat", 0, 0, 1, 1, "INTERNAL", "cn",
                1, 0, "dpa-1", "2025-01-01", "[]", 8192, 1024,
                0.0, 0.0, "https://api.provider.example/v1",
            )

    class Connection:
        def cursor(self):
            return Cursor()

        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    monkeypatch.setattr(llm_gateway_module, "get_db_connection", Connection)
    info = LLMGateway()._get_model_details("model-1")
    assert info["agreement_reviewed_at"] == "2025-01-01"
    assert info["base_url"] == "https://api.provider.example/v1"


def test_cloud_confidential_is_blocked_but_local_is_allowed() -> None:
    gateway = _gateway()
    with pytest.raises(SecurityBlocked) as exc:
        gateway.protect(
            [{"role": "user", "content": "设备序列号 SN-EXAMPLE-001"}],
            provider_type="deepseek",
            data_classification="CONFIDENTIAL",
            data_region="cn",
            provider_allowed_classification="CONFIDENTIAL",
        )
    assert exc.value.reason_code == "AI_SECURITY_CLASSIFICATION_DENIED"

    payload = gateway.protect(
        [{"role": "user", "content": "设备序列号 SN-EXAMPLE-001"}],
        provider_type="local",
        data_classification="CONFIDENTIAL",
        data_region="unknown",
        provider_allowed_classification="CONFIDENTIAL",
    )
    assert payload.metadata["classification"] == "CONFIDENTIAL"

