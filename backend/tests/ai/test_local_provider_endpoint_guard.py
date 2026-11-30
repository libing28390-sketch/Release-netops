"""Local adapters only bypass endpoint allowlists for explicit loopback HTTP."""

from __future__ import annotations

import uuid

import pytest
from fastapi import HTTPException

from core.config import settings


USER = {"username": "admin", "role": "Administrator", "user_id": "u-admin"}


def _create_local_provider(**overrides):
    from ai.api.providers import create_provider
    from ai.schemas.provider import AIProviderCreate

    values = {
        "name": f"Local endpoint guard {uuid.uuid4().hex[:8]}",
        "provider_type": "ollama",
        "base_url": "http://127.0.0.1:11434",
    }
    values.update(overrides)
    return create_provider(AIProviderCreate(**values), user=USER)


def _update_provider(provider_id: str, **fields):
    from ai.api.providers import update_provider
    from ai.schemas.provider import AIProviderUpdate

    return update_provider(provider_id, AIProviderUpdate(**fields), user=USER)


@pytest.mark.parametrize("provider_type", ["local", "ollama"])
def test_loopback_http_local_provider_remains_exempt_from_deployment_allowlist(isolated_db, monkeypatch, provider_type):
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "")

    created = _create_local_provider(provider_type=provider_type)

    assert created.base_url == "http://127.0.0.1:11434"


def test_local_provider_requires_an_explicit_endpoint(isolated_db, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "")

    with pytest.raises(HTTPException) as blocked:
        _create_local_provider(base_url=None)

    assert blocked.value.status_code == 400
    assert "base_url is required" in str(blocked.value.detail)


@pytest.mark.parametrize("provider_type", ["local", "ollama"])
def test_remote_https_local_provider_creation_respects_configured_deployment_allowlist(isolated_db, monkeypatch, provider_type):
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "other.example.test")

    with pytest.raises(HTTPException) as blocked:
        _create_local_provider(
            provider_type=provider_type,
            base_url="https://api.remote.test/v1",
            approved_endpoint_patterns=["https://api.remote.test/v1"],
        )

    assert blocked.value.status_code == 400
    assert "AI_PROVIDER_ENDPOINT_ALLOWLIST" in str(blocked.value.detail)


@pytest.mark.parametrize("provider_type", ["local", "ollama"])
def test_remote_local_provider_must_match_its_provider_endpoint_patterns(isolated_db, monkeypatch, provider_type):
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "api.remote.test")

    with pytest.raises(HTTPException) as blocked:
        _create_local_provider(
            provider_type=provider_type,
            base_url="https://api.remote.test/v1",
            approved_endpoint_patterns=["https://api.remote.test/v2/*"],
        )

    assert blocked.value.status_code == 400
    assert "base_url is not covered by approved_endpoint_patterns" in str(blocked.value.detail)


@pytest.mark.parametrize("provider_type", ["local", "ollama"])
def test_update_local_provider_to_remote_https_respects_configured_deployment_allowlist(isolated_db, monkeypatch, provider_type):
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "other.example.test")
    created = _create_local_provider(provider_type=provider_type)

    with pytest.raises(HTTPException) as blocked:
        _update_provider(created.id, base_url="https://api.remote.test/v1")

    assert blocked.value.status_code == 400
    assert "AI_PROVIDER_ENDPOINT_ALLOWLIST" in str(blocked.value.detail)


def test_update_remote_local_provider_must_match_its_provider_endpoint_patterns(isolated_db, monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "api.remote.test")
    created = _create_local_provider(
        base_url="https://api.remote.test/v1",
        approved_endpoint_patterns=["https://api.remote.test/v1"],
    )

    with pytest.raises(HTTPException) as blocked:
        _update_provider(created.id, approved_endpoint_patterns=["https://api.remote.test/v2/*"])

    assert blocked.value.status_code == 400
    assert "base_url is not covered by approved_endpoint_patterns" in str(blocked.value.detail)


class _Cursor:
    def __init__(self, row):
        self.row = row

    def execute(self, *_args, **_kwargs):
        return self

    def fetchone(self):
        return self.row


class _Connection:
    def __init__(self, row):
        self._cursor = _Cursor(row)

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def cursor(self):
        return self._cursor


def _provider_row(*, provider_type, base_url, patterns, encrypted_key="encrypted-key"):
    return (
        "provider-local-guard",
        "Local guard provider",
        provider_type,
        base_url,
        encrypted_key,
        30,
        0,
        None,
        1,
        patterns,
        None,
    )


@pytest.mark.parametrize(
    ("base_url", "patterns", "deployment_allowlist", "reason"),
    [
        (
            "https://api.remote.test/v1",
            '["https://api.remote.test/v1"]',
            "other.example.test",
            "deployment",
        ),
        (
            "https://api.remote.test/v1",
            '["https://api.remote.test/v2/*"]',
            "api.remote.test",
            "provider",
        ),
    ],
)
@pytest.mark.parametrize("provider_type", ["local", "ollama"])
def test_runtime_blocks_remote_local_provider_before_decrypt_or_factory(
    monkeypatch, base_url, patterns, deployment_allowlist, reason, provider_type
):
    import ai.gateway.llm_gateway as gateway_module
    from ai.gateway.exceptions import AIProviderUnsupportedException

    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", deployment_allowlist)
    monkeypatch.setattr(
        gateway_module,
        "get_db_connection",
        lambda: _Connection(
            _provider_row(provider_type=provider_type, base_url=base_url, patterns=patterns)
        ),
    )
    monkeypatch.setattr(
        gateway_module,
        "decrypt_api_key",
        lambda *_args, **_kwargs: pytest.fail(f"{reason} endpoint guard must run before key decryption"),
    )
    monkeypatch.setattr(
        gateway_module,
        "provider_adapter",
        lambda *_args, **_kwargs: pytest.fail(f"{reason} endpoint guard must run before adapter lookup"),
    )

    with pytest.raises(AIProviderUnsupportedException):
        gateway_module.LLMGateway()._get_provider_instance("provider-local-guard")


def test_runtime_still_allows_explicit_loopback_http_before_provider_creation(monkeypatch):
    import ai.gateway.llm_gateway as gateway_module

    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "")
    row = _provider_row(
        provider_type="ollama",
        base_url="http://127.0.0.1:11434",
        patterns="[]",
        encrypted_key=None,
    )
    monkeypatch.setattr(gateway_module, "get_db_connection", lambda: _Connection(row))
    monkeypatch.setattr(gateway_module, "decrypt_api_key", lambda *_args, **_kwargs: None)
    adapters = []

    class _Provider:
        def __init__(self, provider_data, *, api_key=None):
            self.provider_data = provider_data
            self.api_key = api_key

    def _adapter(provider_type):
        adapters.append(provider_type)
        return _Provider

    monkeypatch.setattr(gateway_module, "provider_adapter", _adapter)

    instance = gateway_module.LLMGateway()._get_provider_instance("provider-local-guard")

    assert isinstance(instance, _Provider)
    assert adapters == ["ollama"]
