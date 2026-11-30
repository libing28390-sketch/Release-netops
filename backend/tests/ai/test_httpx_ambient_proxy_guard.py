from __future__ import annotations

import json

import httpx
import pytest

from ai.providers.openai_compatible import OpenAICompatibleProvider
from core.config import settings


_AMBIENT_PROXY_VARS = {
    "HTTP_PROXY": "http://ambient-http-proxy.invalid:8001",
    "HTTPS_PROXY": "http://ambient-https-proxy.invalid:8002",
    "ALL_PROXY": "http://ambient-all-proxy.invalid:8003",
    "http_proxy": "http://ambient-http-proxy-lower.invalid:8004",
    "https_proxy": "http://ambient-https-proxy-lower.invalid:8005",
    "all_proxy": "http://ambient-all-proxy-lower.invalid:8006",
}
_PROVIDER_PROXY = "http://proxy.allowed.test:8080"
_BASE_URL = "https://api.allowed.test/v1"


def _set_ambient_proxy_environment(monkeypatch):
    for name, value in _AMBIENT_PROXY_VARS.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)


class _CapturedAsyncClient:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.is_closed = False

    async def __aenter__(self):
        return self

    async def __aexit__(self, *_args):
        return False

    async def get(self, *_args, **_kwargs):
        return _ProbeResponse()

    async def post(self, *_args, **_kwargs):
        return _ProbeResponse()


class _ProbeResponse:
    status_code = 200

    @staticmethod
    def json():
        return {"data": [{"embedding": [0.1, 0.2]}]}


@pytest.mark.anyio
async def test_openai_compatible_client_ignores_ambient_proxy_and_keeps_provider_proxy(monkeypatch):
    import ai.providers.openai_compatible as provider_module

    _set_ambient_proxy_environment(monkeypatch)
    captured = []

    def capture_client(**kwargs):
        captured.append(kwargs)
        return _CapturedAsyncClient(**kwargs)

    monkeypatch.setattr(provider_module.httpx, "AsyncClient", capture_client)

    for proxy_url in (None, _PROVIDER_PROXY):
        provider = OpenAICompatibleProvider({
            "id": f"provider-{len(captured)}",
            "name": "Proxy isolation test",
            "provider_type": "openai_compatible",
            "base_url": _BASE_URL,
            "proxy_url": proxy_url,
        })
        provider._shared_client()

    assert [options["proxy"] for options in captured] == [None, _PROVIDER_PROXY]
    assert all(options["trust_env"] is False for options in captured)


class _Cursor:
    def __init__(self, row=None, rows=()):
        self._row = row
        self._rows = list(rows)

    def fetchone(self):
        return self._row

    def fetchall(self):
        return self._rows


class _Connection:
    def __init__(self, *, model_row=None, provider_row=None):
        self.model_row = model_row
        self.provider_row = provider_row

    def __enter__(self):
        return self

    def __exit__(self, *_args):
        return False

    def execute(self, sql, *_args, **_kwargs):
        if "SELECT model_code FROM ai_model WHERE provider_id" in sql:
            return _Cursor(rows=())
        if "SELECT m.id, m.name, m.model_code, m.model_type" in sql:
            return _Cursor(row=self.model_row)
        if "SELECT p.base_url" in sql:
            return _Cursor(row=self.provider_row)
        raise AssertionError(f"Unexpected database query: {sql}")


@pytest.mark.parametrize("proxy_url", [None, _PROVIDER_PROXY])
def test_model_catalog_client_ignores_ambient_proxy_and_keeps_provider_proxy(monkeypatch, proxy_url):
    from ai.services import model_catalog

    _set_ambient_proxy_environment(monkeypatch)
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "api.allowed.test,proxy.allowed.test")
    monkeypatch.setattr(model_catalog.ai_security_gateway, "assert_egress_allowed", lambda **_kwargs: None)
    monkeypatch.setattr(model_catalog, "deployment_endpoint_allowed", lambda _url: True)
    monkeypatch.setattr(model_catalog, "_provider_endpoint_patterns", lambda *_args: [_BASE_URL])
    monkeypatch.setattr(
        model_catalog,
        "_provider_row",
        lambda _provider_id: (
            "provider-catalog-test",
            "openai_compatible",
            _BASE_URL,
            "encrypted-test-key",
            30,
            proxy_url,
            1,
            json.dumps([_BASE_URL]),
            "unknown",
            None,
        ),
    )
    monkeypatch.setattr(model_catalog, "decrypt_api_key", lambda *_args, **_kwargs: "test-api-key")
    monkeypatch.setattr(model_catalog, "_fetch_pages", lambda *_args, **_kwargs: [])
    monkeypatch.setattr(model_catalog, "get_db_connection", lambda: _Connection())
    captured = []

    class _SyncClient:
        def __enter__(self):
            return self

        def __exit__(self, *_args):
            return False

    def capture_client(**kwargs):
        captured.append(kwargs)
        return _SyncClient()

    monkeypatch.setattr(model_catalog.httpx, "Client", capture_client)

    result = model_catalog.discover_provider_model_catalog(
        "provider-catalog-test",
        user={"role": "Administrator", "username": "catalog-test", "tenant_id": "tenant-default"},
    )

    assert result == []
    assert len(captured) == 1
    assert captured[0]["proxy"] == proxy_url
    assert captured[0]["trust_env"] is False


@pytest.mark.anyio
@pytest.mark.parametrize("model_type", ["chat", "embedding"])
@pytest.mark.parametrize("proxy_url", [None, _PROVIDER_PROXY])
async def test_model_health_client_ignores_ambient_proxy_and_keeps_provider_proxy(
    monkeypatch,
    model_type,
    proxy_url,
):
    from ai.security import crypto
    from ai.services import model_health

    _set_ambient_proxy_environment(monkeypatch)
    monkeypatch.setattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "api.allowed.test,proxy.allowed.test")
    model_id = f"model-health-{model_type}"
    provider_id = f"provider-health-{model_type}"
    model_row = (model_id, model_id, "test-model", model_type, 1, 1, None, None)
    provider_row = (_BASE_URL, "encrypted-test-key", proxy_url, provider_id, None)
    monkeypatch.setattr(
        model_health,
        "get_db_connection",
        lambda: _Connection(model_row=model_row, provider_row=provider_row),
    )
    monkeypatch.setattr(
        model_health,
        "_authorize_direct_probe",
        lambda *_args, operation, **_kwargs: f"{_BASE_URL}/{operation}",
    )
    monkeypatch.setattr(model_health, "_record_model_health", lambda *_args, **_kwargs: {})
    monkeypatch.setattr(crypto, "decrypt_api_key", lambda *_args, **_kwargs: "test-api-key")
    captured = []

    def capture_client(**kwargs):
        captured.append(kwargs)
        return _CapturedAsyncClient(**kwargs)

    monkeypatch.setattr(httpx, "AsyncClient", capture_client)

    result = await model_health.check_model_health(model_id, lightweight=True)

    assert result["success"] is True
    assert len(captured) == 1
    assert captured[0]["proxy"] == proxy_url
    assert captured[0]["trust_env"] is False
