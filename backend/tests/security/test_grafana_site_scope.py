"""Fake-only authorization checks for the shared Grafana bridge."""

from __future__ import annotations

import sys
import importlib
from types import ModuleType, SimpleNamespace

import pytest
from fastapi import HTTPException
from starlette.requests import Request
from starlette.responses import Response


@pytest.fixture
def grafana_bridge(monkeypatch: pytest.MonkeyPatch):
    """Load the route without database.core or dotenv, and restore modules after."""
    # The normal database package loads .env on import. Replace only the
    # module boundary needed by this fake-only authorization test.
    database_module = ModuleType("database")
    database_module.get_db_connection = lambda: None
    monkeypatch.setitem(sys.modules, "database", database_module)

    config_module = ModuleType("core.config")
    config_module.settings = SimpleNamespace(SESSION_TTL_SECONDS=7200)
    monkeypatch.setitem(sys.modules, "core.config", config_module)

    services_package = ModuleType("services")
    services_package.__path__ = []
    audit_module = ModuleType("services.audit_service")
    audit_module.log_audit_event = lambda *args, **kwargs: None
    notification_module = ModuleType("services.notification_service")
    services_package.notification_service = notification_module
    monkeypatch.setitem(sys.modules, "services", services_package)
    monkeypatch.setitem(sys.modules, "services.audit_service", audit_module)
    monkeypatch.setitem(sys.modules, "services.notification_service", notification_module)

    api_package = importlib.import_module("api")
    had_users_attr = hasattr(api_package, "users")
    previous_users_attr = getattr(api_package, "users", None)
    monkeypatch.delitem(sys.modules, "api.users", raising=False)
    users = importlib.import_module("api.users")
    try:
        yield users, database_module
    finally:
        if had_users_attr:
            api_package.users = previous_users_attr
        else:
            api_package.__dict__.pop("users", None)


class _FakeScopeConnection:
    def __init__(self, rows: list[dict[str, str]]) -> None:
        self.rows = rows
        self.closed = False

    def execute(self, sql: str, params: tuple[str, ...]):
        assert "FROM user_resource_scopes" in sql
        assert params == ("site-viewer", "asset")
        return self

    def fetchall(self) -> list[dict[str, str]]:
        return self.rows

    def close(self) -> None:
        self.closed = True


def _site_scoped_viewer() -> dict[str, str]:
    return {
        "user_id": "site-viewer",
        "username": "site-viewer",
        "role": "Operator",
        "role_profile": "Platform Viewer",
        "scope_mode": "restricted",
        "tenant_id": "tenant-default",
    }


def _request(path: str, method: str = "POST") -> Request:
    return Request({
        "type": "http",
        "http_version": "1.1",
        "method": method,
        "scheme": "https",
        "path": path,
        "query_string": b"",
        "headers": [(b"authorization", b"Bearer fake-session-token")],
        "server": ("test", 443),
        "client": ("127.0.0.1", 12345),
    })


def _install_site_scope(
    monkeypatch: pytest.MonkeyPatch,
    database_module: ModuleType,
) -> _FakeScopeConnection:
    connection = _FakeScopeConnection([
        {
            "scope_type": "site",
            "scope_id": "site-a",
            "actions_json": '["view"]',
        },
    ])
    monkeypatch.setattr(database_module, "get_db_connection", lambda: connection)
    return connection


def test_site_scoped_user_cannot_obtain_grafana_session_cookie(
    grafana_bridge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    users, database_module = grafana_bridge
    connection = _install_site_scope(monkeypatch, database_module)
    response = Response()

    with pytest.raises(HTTPException) as denied:
        users.create_grafana_session(
            _request("/api/grafana/session"),
            response,
            user=_site_scoped_viewer(),
        )

    assert denied.value.status_code == 403
    assert users.GRAFANA_SESSION_COOKIE not in response.headers.get("set-cookie", "")
    assert connection.closed


def test_site_scoped_user_cannot_receive_shared_grafana_identity(
    grafana_bridge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    users, database_module = grafana_bridge
    connection = _install_site_scope(monkeypatch, database_module)
    response = Response()

    with pytest.raises(HTTPException) as denied:
        users.authenticate_grafana_proxy(response, user=_site_scoped_viewer())

    assert denied.value.status_code == 403
    assert "x-grafana-user" not in response.headers
    assert "x-grafana-role" not in response.headers
    assert connection.closed


def test_tenant_role_cannot_use_unscoped_shared_datasource(grafana_bridge, monkeypatch):
    users, _ = grafana_bridge
    monkeypatch.setattr(users, "TENANT_ISOLATION_ENABLED", True)
    monkeypatch.setattr(users, "enforce_resource_scope", lambda *_args: None)

    with pytest.raises(HTTPException) as denied:
        users._enforce_grafana_asset_scope({"role": "Administrator", "tenant_id": "tenant-a"})
    assert denied.value.detail["code"] == "GRAFANA_GLOBAL_SCOPE_REQUIRED"
    users._enforce_grafana_asset_scope({"role": "Administrator", "tenant_id": ""})


def test_existing_grafana_session_is_denied_on_next_auth_after_scope_narrows(
    grafana_bridge,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    users, database_module = grafana_bridge
    scope_rows: list[dict[str, str]] = []
    connections: list[_FakeScopeConnection] = []

    def get_connection() -> _FakeScopeConnection:
        connection = _FakeScopeConnection(scope_rows)
        connections.append(connection)
        return connection

    monkeypatch.setattr(database_module, "get_db_connection", get_connection)
    user = {
        **_site_scoped_viewer(),
        "scope_mode": "legacy",
    }

    # The shared dashboard is allowed while the account has legacy global view.
    initial = users.authenticate_grafana_proxy(Response(), user=user)
    assert initial.status_code == 204
    assert initial.headers["x-grafana-user"] == "site-viewer"

    # Revoke global visibility and leave only an explicit site grant. The next
    # proxy auth request with the existing Grafana cookie must fail closed.
    scope_rows.append({
        "scope_type": "site",
        "scope_id": "site-a",
        "actions_json": '["view"]',
    })
    with pytest.raises(HTTPException) as denied:
        users.authenticate_grafana_proxy(Response(), user=user)

    assert denied.value.status_code == 403
    assert len(connections) == 2
    assert all(connection.closed for connection in connections)
