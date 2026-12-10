"""PR01: trusted client address and audit access (AUD-01, AUD-03, list projection)."""
from __future__ import annotations

import asyncio
import json

import pytest
from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.testclient import TestClient

from api import audit, users
from core import client_ip
from database import get_db_connection
from services import audit_service


def _request(peer: str | None, headers: dict[str, str] | None = None) -> Request:
    raw = [(k.lower().encode(), v.encode()) for k, v in (headers or {}).items()]
    return Request({
        "type": "http", "method": "GET", "path": "/", "query_string": b"", "headers": raw,
        "client": (peer, 1234) if peer else None, "server": ("testserver", 80), "scheme": "http",
    })


@pytest.fixture(autouse=True)
def _trust_defaults(monkeypatch):
    monkeypatch.setenv("NEXORA_TRUSTED_PROXY_CIDRS", "127.0.0.1/32,::1/128,172.18.0.0/16")
    monkeypatch.setenv("NEXORA_TRUSTED_PROXY_HOSTS", "")
    client_ip.reset_cache_for_tests()
    yield
    client_ip.reset_cache_for_tests()


@pytest.mark.parametrize(("peer", "headers", "expected"), [
    # Direct connection: forwarding headers from an untrusted peer are ignored.
    ("198.51.100.9", {"X-Forwarded-For": "1.2.3.4"}, ("198.51.100.9", "direct")),
    # Through Nginx: Nginx appends the real peer on the right.
    ("172.18.0.5", {"X-Forwarded-For": "203.0.113.7"}, ("203.0.113.7", "trusted_proxy")),
    # Client forged a left entry; the rightmost untrusted hop wins.
    ("172.18.0.5", {"X-Forwarded-For": "10.9.9.9, 203.0.113.7"}, ("203.0.113.7", "trusted_proxy")),
    # Two trusted proxies in a row.
    ("127.0.0.1", {"X-Forwarded-For": "203.0.113.7, 172.18.0.5"}, ("203.0.113.7", "trusted_proxy")),
    # IPv6 client.
    ("172.18.0.5", {"X-Forwarded-For": "2001:db8::42"}, ("2001:db8::42", "trusted_proxy")),
    # IPv4-mapped IPv6 peer is normalised before the trust check.
    ("::ffff:172.18.0.5", {"X-Forwarded-For": "203.0.113.7"}, ("203.0.113.7", "trusted_proxy")),
    # Malformed hop stops the walk; never trust what lies left of it.
    ("172.18.0.5", {"X-Forwarded-For": "203.0.113.7, not-an-ip"}, ("172.18.0.5", "unknown")),
    # Proxy with no forwarding header: report the proxy as unverified.
    ("172.18.0.5", {}, ("172.18.0.5", "unknown")),
    (None, {}, (None, "unknown")),
])
def test_aud01_client_address_resolution(peer, headers, expected):
    resolved = client_ip.resolve_client_address(_request(peer, headers))
    assert (resolved.ip, resolved.source) == expected


def test_aud01_wildcard_trust_is_ignored(monkeypatch):
    monkeypatch.setenv("NEXORA_TRUSTED_PROXY_CIDRS", "*")
    resolved = client_ip.resolve_client_address(_request("198.51.100.9", {"X-Forwarded-For": "1.2.3.4"}))
    assert (resolved.ip, resolved.source) == ("198.51.100.9", "direct")


def test_login_audit_records_resolved_client(make_user, monkeypatch):
    events: list[dict] = []
    monkeypatch.setattr(users, "log_audit_event", lambda **event: events.append(event) or "evt")
    monkeypatch.setattr(users.limiter, "enabled", False)
    make_user("pr01_ip")
    request = _request("172.18.0.5", {"X-Forwarded-For": "10.0.0.1, 203.0.113.7", "User-Agent": "pytest-agent"})
    asyncio.run(users.login(request, Response(), {"username": "pr01_ip", "password": "x"}))
    success = [e for e in events if e["event_type"] == "LOGIN_SUCCESS"][0]
    assert success["source_ip"] == "203.0.113.7"
    assert success["ip_source"] == "trusted_proxy"
    assert success["user_agent"] == "pytest-agent"


def _app(user: dict | None) -> TestClient:
    app = FastAPI()
    app.include_router(audit.router, prefix="/api")

    def _current(_request):
        return user

    import core.rbac as rbac
    app.dependency_overrides = {}
    rbac_get = rbac._get_current_user
    rbac._get_current_user = _current  # restored by the caller fixture
    client = TestClient(app)
    client._restore = lambda: setattr(rbac, "_get_current_user", rbac_get)  # type: ignore[attr-defined]
    return client


@pytest.fixture()
def client_for():
    clients = []

    def _make(user):
        client = _app(user)
        clients.append(client)
        return client

    yield _make
    for client in clients:
        client._restore()


def _seed(isolated_db):
    audit_service.log_audit_event(
        event_type="LOGIN_FAILED", category="identity", severity="medium", status="failed",
        summary="bad password", actor_username="mallory", source_ip="203.0.113.50",
        ip_source="trusted_proxy", user_agent="ua", details={"password": "secret", "note": "n"},
        tenant_id="tenant-default",
    )
    audit_service.log_audit_event(
        event_type="USER_UPDATE", category="auth", severity="low", status="success",
        summary="profile\x00 update", actor_username="alice", source_ip="198.51.100.1",
    )


@pytest.mark.parametrize("user", [
    None,
    {"id": "v", "username": "viewer", "role": "Viewer"},
    {"id": "o", "username": "operator", "role": "Operator"},
])
def test_aud03_non_admin_cannot_read_audit(isolated_db, client_for, user):
    _seed(isolated_db)
    client = client_for(user)
    expected = 401 if user is None else 403
    assert client.get("/api/audit/events").status_code == expected
    with get_db_connection() as conn:
        event_id = conn.execute("SELECT id FROM audit_events LIMIT 1").fetchone()["id"]
    assert client.get(f"/api/audit/events/{event_id}").status_code == expected


def test_admin_list_is_projected_filterable_and_detail_is_redacted(isolated_db, client_for):
    _seed(isolated_db)
    client = client_for({"id": "a", "username": "admin", "role": "Administrator", "tenant_id": ""})

    body = client.get("/api/audit/events").json()
    assert body["total"] == 2
    item = body["items"][0]
    for hidden in ("details", "details_json", "before_json", "after_json", "user_agent"):
        assert hidden not in item
    assert {"source_ip", "ip_source", "request_id"} <= set(item)

    by_ip = client.get("/api/audit/events", params={"source_ip": "203.0.113.50"}).json()
    assert by_ip["total"] == 1 and by_ip["items"][0]["actor_username"] == "mallory"
    by_search = client.get("/api/audit/events", params={"search": "198.51.100"}).json()
    assert by_search["total"] == 1
    # identity and auth are the same category.
    assert client.get("/api/audit/events", params={"category": "auth"}).json()["total"] == 2

    event_id = by_ip["items"][0]["id"]
    detail = client.get(f"/api/audit/events/{event_id}").json()
    assert detail["details"]["password"] == "[REDACTED]"
    assert detail["user_agent"] == "ua"

    with get_db_connection() as conn:
        row = conn.execute("SELECT summary, occurred_at FROM audit_events WHERE actor_username = 'alice'").fetchone()
    assert "\x00" not in row["summary"]
    assert row["occurred_at"] is not None


def test_aud04_tenant_scope_hides_other_and_unknown_rows(isolated_db):
    _seed(isolated_db)
    scoped = audit_service.list_audit_events(tenant_id="tenant-default", include_system=False)
    assert [i["actor_username"] for i in scoped["items"]] == ["mallory"]
    other = audit_service.list_audit_events(tenant_id="tenant-other", include_system=False)
    assert other["total"] == 0
    with get_db_connection() as conn:
        alice_id = conn.execute("SELECT id FROM audit_events WHERE actor_username = 'alice'").fetchone()["id"]
    assert audit_service.get_audit_event(alice_id, tenant_id="tenant-default", include_system=False) is None
    assert audit_service.get_audit_event(alice_id) is not None
