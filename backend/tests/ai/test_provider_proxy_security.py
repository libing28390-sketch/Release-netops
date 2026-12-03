from __future__ import annotations

import traceback
import json
import importlib.util
import sys
from pathlib import Path
import uuid
import sqlite3
from contextlib import contextmanager

import httpx
import pytest

from ai.api import providers as providers_api
from ai.gateway.exceptions import AINetworkException, AIProviderUnsupportedException
from ai.gateway.llm_gateway import LLMGateway
from ai.providers.openai_compatible import OpenAICompatibleProvider
from ai.security.crypto import decrypt_provider_proxy_url
from ai.security.provider_proxy import (
    ProviderProxySecurityError,
    assert_provider_proxy_allowed,
    resolve_provider_proxy_url,
    store_provider_proxy_url,
)
from core.config import settings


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


class _FakeHTTPClient:
    def __init__(self):
        self.calls = []

    async def post(self, *_args, **_kwargs):
        self.calls.append("post")

    def stream(self, *_args, **_kwargs):
        self.calls.append("stream")
        return None


def test_disallowed_proxy_is_blocked_before_provider_or_http_client_creation(monkeypatch):
    import ai.gateway.llm_gateway as gateway_module

    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "api.allowed.test")
    row = (
        "provider-test", "Allowed provider", "openai_compatible",
        "https://api.allowed.test/v1", None, 30, 0,
        "http://proxy.disallowed.test:8080", 1,
        '["https://api.allowed.test/v1"]', None,
    )
    client = _FakeHTTPClient()
    provider_factories = []

    class _FakeProvider:
        max_retries = 0

        def __init__(self, *_args, **_kwargs):
            self.client = client

    def _provider_adapter(_provider_type):
        provider_factories.append(_provider_type)
        return _FakeProvider

    monkeypatch.setattr(gateway_module, "get_db_connection", lambda: _Connection(row))
    monkeypatch.setattr(gateway_module, "provider_adapter", _provider_adapter)
    monkeypatch.setattr(
        gateway_module,
        "decrypt_api_key",
        lambda *_args, **_kwargs: pytest.fail("proxy policy must run before key decryption"),
    )

    with pytest.raises(AIProviderUnsupportedException) as blocked:
        LLMGateway()._get_provider_instance("provider-test")

    assert "proxy.disallowed.test" not in str(blocked.value)
    assert "test-proxy-secret" not in str(blocked.value)
    assert provider_factories == []
    assert client.calls == []


def test_existing_cloud_provider_is_blocked_when_deployment_allowlist_is_empty(monkeypatch):
    import ai.gateway.llm_gateway as gateway_module

    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "")
    row = (
        "provider-test", "Legacy provider", "openai_compatible",
        "https://api.allowed.test/v1", None, 30, 0, None, 1,
        '["https://api.allowed.test/v1"]', None,
    )
    monkeypatch.setattr(gateway_module, "get_db_connection", lambda: _Connection(row))
    monkeypatch.setattr(
        gateway_module,
        "decrypt_api_key",
        lambda *_args, **_kwargs: pytest.fail("endpoint policy must run before key decryption"),
    )

    with pytest.raises(AIProviderUnsupportedException) as blocked:
        LLMGateway()._get_provider_instance("provider-test")

    assert "deployment allowlist" in str(blocked.value)


def test_proxy_requires_a_nonempty_deployment_allowlist(monkeypatch):
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "")

    with pytest.raises(providers_api.HTTPException) as blocked:
        providers_api._validate_deployment_proxy("http://proxy.example.test:8080")

    assert blocked.value.status_code == 400
    assert "AI_PROVIDER_ENDPOINT_ALLOWLIST" in str(blocked.value.detail)


def test_proxy_storage_encrypts_complete_url_and_binds_provider_id(monkeypatch):
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", "provider-proxy-test-master-secret-123", raising=False)
    monkeypatch.setattr(settings, "AI_PROVIDER_KEY_ENCRYPTION_KEYS", "", raising=False)
    monkeypatch.setenv("AI_PROVIDER_KEY_ENCRYPTION_KEYS", "")
    raw_url = "http://test-user:test-proxy-secret@proxy.allowed.test:8080/path?token=query-secret#fragment-secret"

    safe_url, encrypted_url = store_provider_proxy_url(raw_url, "provider-a")

    assert safe_url == "http://proxy.allowed.test:8080"
    assert all(secret not in safe_url for secret in ("test-user", "test-proxy-secret", "path", "query-secret", "fragment-secret"))
    assert encrypted_url and raw_url not in encrypted_url
    assert decrypt_provider_proxy_url(encrypted_url, provider_id="provider-a") == raw_url
    assert resolve_provider_proxy_url(safe_url, encrypted_url, "provider-a") == raw_url
    with pytest.raises(ProviderProxySecurityError):
        resolve_provider_proxy_url(safe_url, encrypted_url, "provider-b")


def test_proxy_resolution_only_accepts_safe_legacy_value_without_cipher():
    assert resolve_provider_proxy_url("http://proxy.allowed.test:8080", None, "provider-a") == "http://proxy.allowed.test:8080"
    for legacy_value in (
        "http://test-user:test-proxy-secret@proxy.allowed.test:8080",
        "http://proxy.allowed.test:8080/private-path",
        "http://proxy.allowed.test:8080?token=secret",
        "http://proxy.allowed.test:8080#secret",
    ):
        with pytest.raises(ProviderProxySecurityError):
            resolve_provider_proxy_url(legacy_value, None, "provider-a")


def test_proxy_guard_requires_valid_host_and_matching_nonempty_allowlist(monkeypatch):
    proxy_url = "http://proxy.allowed.test:8080"
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "")
    with pytest.raises(ProviderProxySecurityError):
        assert_provider_proxy_allowed(proxy_url)

    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "api.allowed.test")
    with pytest.raises(ProviderProxySecurityError):
        assert_provider_proxy_allowed(proxy_url)

    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "proxy.allowed.test")
    assert_provider_proxy_allowed(proxy_url)

    with pytest.raises(ProviderProxySecurityError):
        assert_provider_proxy_allowed("http://:invalid")


class _StreamErrorContext:
    def __init__(self, error):
        self.error = error

    async def __aenter__(self):
        raise self.error

    async def __aexit__(self, *_args):
        return False


class _FailingHTTPClient:
    def __init__(self, error_text):
        self.error_text = error_text

    async def post(self, *_args, **_kwargs):
        raise httpx.ProxyError(self.error_text)

    def stream(self, *_args, **_kwargs):
        return _StreamErrorContext(httpx.ProxyError(self.error_text))


@pytest.mark.anyio
async def test_proxy_transport_errors_and_stream_logs_hide_userinfo(monkeypatch, caplog):
    username = "test-user"
    secret = "test-proxy-secret"
    raw_proxy_url = f"http://{username}:{secret}@proxy.allowed.test:8080"
    provider = OpenAICompatibleProvider(
        {
            "id": "provider-test",
            "name": "Proxy test provider",
            "provider_type": "openai_compatible",
            "base_url": "https://api.allowed.test/v1",
            "proxy_url": raw_proxy_url,
        }
    )
    monkeypatch.setattr(provider, "_shared_client", lambda: _FailingHTTPClient(f"proxy rejected {raw_proxy_url}"))
    gateway = LLMGateway()
    messages = [{"role": "user", "content": "hello"}]

    with pytest.raises(AINetworkException) as sync_error:
        await provider.chat(messages, model="test-model")
    gateway._clear_exception_context(sync_error.value)
    assert username not in str(sync_error.value)
    assert secret not in str(sync_error.value)
    sync_traceback = "".join(traceback.format_exception(
        type(sync_error.value), sync_error.value, sync_error.value.__traceback__
    ))
    assert username not in sync_traceback
    assert secret not in sync_traceback
    assert sync_error.value.__context__ is None

    with pytest.raises(AINetworkException) as stream_error:
        async for _ in provider.chat_stream(messages, model="test-model"):
            pass
    gateway._clear_exception_context(stream_error.value)
    assert username not in str(stream_error.value)
    assert secret not in str(stream_error.value)
    stream_traceback = "".join(traceback.format_exception(
        type(stream_error.value), stream_error.value, stream_error.value.__traceback__
    ))
    assert username not in stream_traceback
    assert secret not in stream_traceback
    assert username not in caplog.text
    assert secret not in caplog.text


def test_provider_api_masks_proxy_userinfo_and_preserves_it_when_summary_is_echoed(isolated_db, monkeypatch):
    from ai.schemas.provider import AIProviderCreate, AIProviderUpdate

    monkeypatch.setattr(
        settings,
        "AI_PROVIDER_ENDPOINT_ALLOWLIST",
        "api.allowed.test, proxy.allowed.test",
    )
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", "provider-proxy-test-master-secret-123", raising=False)
    monkeypatch.setattr(settings, "AI_PROVIDER_KEY_ENCRYPTION_KEYS", "", raising=False)
    monkeypatch.setenv("AI_PROVIDER_KEY_ENCRYPTION_KEYS", "")
    raw_proxy_url = "http://test-user:test-proxy-secret@proxy.allowed.test:8080/proxy?token=query-secret#fragment-secret"
    user = {"username": "admin", "role": "Administrator"}
    created = providers_api.create_provider(
        AIProviderCreate(
            name="Proxy security test",
            provider_type="openai_compatible",
            base_url="https://api.allowed.test/v1",
            proxy_url=raw_proxy_url,
        ),
        user=user,
    )

    sanitized_proxy_url = "http://proxy.allowed.test:8080"
    assert created.proxy_url == sanitized_proxy_url
    assert "test-user" not in created.model_dump_json()
    assert "test-proxy-secret" not in created.model_dump_json()
    with providers_api.get_db_connection() as conn:
        created_cipher = conn.execute(
            "SELECT proxy_url_encrypted FROM ai_provider WHERE id = ?",
            (created.id,),
        ).fetchone()[0]

    # The editor receives only the safe summary. Echoing it back must not
    # silently erase the stored proxy authentication.
    updated = providers_api.update_provider(
        created.id,
        AIProviderUpdate(proxy_url=created.proxy_url),
        user=user,
    )
    assert updated.proxy_url == sanitized_proxy_url
    assert "test-proxy-secret" not in updated.model_dump_json()
    with providers_api.get_db_connection() as conn:
        stored_proxy, encrypted_proxy = conn.execute(
            "SELECT proxy_url, proxy_url_encrypted FROM ai_provider WHERE id = ?",
            (created.id,),
        ).fetchone()
    assert stored_proxy == sanitized_proxy_url
    assert encrypted_proxy and raw_proxy_url not in encrypted_proxy
    assert encrypted_proxy == created_cipher
    assert decrypt_provider_proxy_url(encrypted_proxy, provider_id=created.id) == raw_proxy_url


def test_model_catalog_blocks_disallowed_proxy_before_key_decryption_or_client_creation(isolated_db, monkeypatch):
    from fastapi import HTTPException

    from ai.services import model_catalog

    provider_id = "provider-catalog-proxy-blocked"
    base_url = "https://api.allowed.test/v1"
    with providers_api.get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO ai_provider (
                id, name, provider_type, base_url, api_key_encrypted, proxy_url,
                proxy_url_encrypted, enabled, created_at, updated_at,
                approved_endpoint_patterns_json
            ) VALUES (?, ?, 'openai_compatible', ?, 'encrypted-test-key', ?, NULL, 1, ?, ?, ?)
            """,
            (
                provider_id,
                provider_id,
                base_url,
                "http://proxy.disallowed.test:8080",
                "2026-11-30T00:00:00Z",
                "2026-11-30T00:00:00Z",
                json.dumps([base_url]),
            ),
        )
        conn.commit()

    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "api.allowed.test")
    monkeypatch.setattr(model_catalog.ai_security_gateway, "assert_egress_allowed", lambda **_kwargs: None)
    monkeypatch.setattr(
        model_catalog,
        "decrypt_api_key",
        lambda *_args, **_kwargs: pytest.fail("proxy guard must run before provider key decryption"),
    )
    monkeypatch.setattr(
        model_catalog.httpx,
        "Client",
        lambda **_kwargs: pytest.fail("proxy guard must run before HTTP client creation"),
    )

    with pytest.raises(HTTPException) as blocked:
        model_catalog.discover_provider_model_catalog(
            provider_id,
            user={"role": "Administrator", "username": "catalog-test", "tenant_id": "tenant-default"},
        )

    assert blocked.value.status_code == 403
    assert "proxy.disallowed.test" not in str(blocked.value.detail)


@pytest.mark.anyio
async def test_embedding_health_probe_blocks_proxy_before_key_decryption_or_client_creation(isolated_db, monkeypatch):
    from ai.security import crypto
    from ai.services import model_health

    provider_id = "provider-health-proxy-blocked"
    model_id = "model-health-proxy-blocked"
    base_url = "https://api.allowed.test/v1"
    now = "2026-11-30T00:00:00Z"
    with providers_api.get_db_connection() as conn:
        conn.execute(
            """
            INSERT INTO ai_provider (
                id, name, provider_type, base_url, api_key_encrypted, proxy_url,
                proxy_url_encrypted, enabled, created_at, updated_at,
                approved_endpoint_patterns_json
            ) VALUES (?, ?, 'openai_compatible', ?, 'encrypted-test-key', ?, NULL, 1, ?, ?, ?)
            """,
            (
                provider_id,
                provider_id,
                base_url,
                "http://proxy.disallowed.test:8080",
                now,
                now,
                json.dumps([base_url]),
            ),
        )
        conn.execute(
            "INSERT INTO ai_model (id, provider_id, name, model_code, model_type, enabled, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'embedding', 1, ?, ?)",
            (model_id, provider_id, model_id, "embedding-proxy-blocked", now, now),
        )
        conn.commit()

    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "api.allowed.test")
    monkeypatch.setattr(model_health, "_authorize_direct_probe", lambda *_args, **_kwargs: f"{base_url}/embeddings")
    decrypt_calls = []
    client_calls = []
    monkeypatch.setattr(crypto, "decrypt_api_key", lambda *_args, **_kwargs: decrypt_calls.append(True))
    monkeypatch.setattr(httpx, "AsyncClient", lambda **_kwargs: client_calls.append(True))

    result = await model_health.check_model_health(model_id, lightweight=True)

    assert result["success"] is False
    assert decrypt_calls == []
    assert client_calls == []


def test_proxy_ciphertext_reencrypt_script_supports_dry_run_and_rotation(isolated_db, monkeypatch):
    provider_id = f"provider-proxy-rotation-{uuid.uuid4().hex[:12]}"
    raw_url = "http://rotation-user:rotation-secret@proxy.rotation.test:8080/proxy?token=rotation-query"
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", "", raising=False)
    monkeypatch.setattr(
        settings,
        "AI_PROVIDER_KEY_ENCRYPTION_KEYS",
        "k1:old-provider-master-key-0123456789",
        raising=False,
    )
    monkeypatch.setattr(settings, "AI_PROVIDER_KEY_ID", "k1", raising=False)
    safe_url, old_cipher = store_provider_proxy_url(raw_url, provider_id)
    assert safe_url == "http://proxy.rotation.test:8080"
    assert old_cipher and old_cipher.startswith("aip:v1:k1:")

    with providers_api.get_db_connection() as conn:
        conn.execute(
            "INSERT INTO ai_provider (id, name, provider_type, proxy_url, proxy_url_encrypted, enabled, created_at, updated_at) "
            "VALUES (?, ?, 'openai_compatible', ?, ?, 1, ?, ?)",
            (
                provider_id,
                provider_id,
                safe_url,
                old_cipher,
                "2026-11-30T00:00:00Z",
                "2026-11-30T00:00:00Z",
            ),
        )
        conn.commit()

    monkeypatch.setattr(
        settings,
        "AI_PROVIDER_KEY_ENCRYPTION_KEYS",
        "k1:old-provider-master-key-0123456789,k2:new-provider-master-key-0123456789",
        raising=False,
    )
    monkeypatch.setattr(settings, "AI_PROVIDER_KEY_ID", "k2", raising=False)
    path = Path(__file__).resolve().parents[3] / "scripts" / "ai_provider_key_reencrypt.py"
    spec = importlib.util.spec_from_file_location("nexora_provider_proxy_reencrypt", path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)

    dry_run_report = module.run(dry_run=True)
    dry_stats = dry_run_report["proxy_urls"]["ai_provider"]
    assert dry_stats["rows"] == 1
    assert dry_stats["upgraded"] == 1
    assert dry_stats["failed"] == 0
    assert raw_url not in repr(dry_run_report)
    assert old_cipher not in repr(dry_run_report)
    with providers_api.get_db_connection() as conn:
        assert conn.execute(
            "SELECT proxy_url_encrypted FROM ai_provider WHERE id = ?",
            (provider_id,),
        ).fetchone()[0] == old_cipher

    report = module.run(dry_run=False)
    assert report["status"] == "PASS"
    assert raw_url not in repr(report)
    assert old_cipher not in repr(report)
    with providers_api.get_db_connection() as conn:
        new_cipher = conn.execute(
            "SELECT proxy_url_encrypted FROM ai_provider WHERE id = ?",
            (provider_id,),
        ).fetchone()[0]
    assert new_cipher.startswith("aip:v1:k2:")
    assert decrypt_provider_proxy_url(new_cipher, provider_id=provider_id) == raw_url


def test_proxy_reencrypt_script_uses_sqlite_column_inspection(monkeypatch):
    import database.core as database_core

    provider_id = "provider-sqlite-proxy-rotation"
    raw_url = "http://sqlite-user:sqlite-secret@proxy.sqlite.test:8080"
    monkeypatch.setattr(settings, "CREDENTIAL_ENCRYPTION_KEY", "", raising=False)
    monkeypatch.setattr(
        settings,
        "AI_PROVIDER_KEY_ENCRYPTION_KEYS",
        "k1:old-provider-master-key-0123456789",
        raising=False,
    )
    monkeypatch.setattr(settings, "AI_PROVIDER_KEY_ID", "k1", raising=False)
    safe_url, old_cipher = store_provider_proxy_url(raw_url, provider_id)
    assert safe_url == "http://proxy.sqlite.test:8080"

    connection = sqlite3.connect(":memory:")
    try:
        connection.execute(
            "CREATE TABLE ai_provider (id TEXT PRIMARY KEY, api_key_encrypted TEXT, proxy_url_encrypted TEXT)"
        )
        connection.execute(
            "CREATE TABLE ai_provider_key_rotation (id TEXT PRIMARY KEY, provider_id TEXT, api_key_encrypted TEXT)"
        )
        connection.execute(
            "INSERT INTO ai_provider (id, api_key_encrypted, proxy_url_encrypted) VALUES (?, NULL, ?)",
            (provider_id, old_cipher),
        )
        connection.commit()

        @contextmanager
        def sqlite_connection():
            yield connection

        monkeypatch.setattr(database_core, "_USE_PG", False)
        monkeypatch.setattr(database_core, "get_db_connection", sqlite_connection)
        monkeypatch.setattr(
            settings,
            "AI_PROVIDER_KEY_ENCRYPTION_KEYS",
            "k1:old-provider-master-key-0123456789,k2:new-provider-master-key-0123456789",
            raising=False,
        )
        monkeypatch.setattr(settings, "AI_PROVIDER_KEY_ID", "k2", raising=False)
        path = Path(__file__).resolve().parents[3] / "scripts" / "ai_provider_key_reencrypt.py"
        spec = importlib.util.spec_from_file_location("nexora_provider_proxy_reencrypt_sqlite", path)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)

        dry_run_report = module.run(dry_run=True)
        stats = dry_run_report["proxy_urls"]["ai_provider"]
        assert stats["upgraded"] == 1
        assert stats["failed"] == 0
        report = module.run(dry_run=False)
        assert report["status"] == "PASS"
        new_cipher = connection.execute(
            "SELECT proxy_url_encrypted FROM ai_provider WHERE id = ?",
            (provider_id,),
        ).fetchone()[0]
        assert new_cipher.startswith("aip:v1:k2:")
        assert decrypt_provider_proxy_url(new_cipher, provider_id=provider_id) == raw_url
    finally:
        connection.close()
