"""Platform client for Nexora ``/api/*``, ``/api/open-api/*``, and ``/api/v1/ai/*`` routes."""
from __future__ import annotations

from typing import Any, Iterator, Mapping

from .errors import NexoraAPIError
from .transport import APIResponse, HTTPTransport


class _OpenAPIAdminNamespace:
    """Admin-plane wrapper implementing all 9 ``/api/open-api/*`` routes."""

    def __init__(self, client: NexoraClient) -> None:
        self._client = client

    def create_client(self, payload: Mapping[str, Any]) -> dict[str, Any]:
        """``POST /api/open-api/clients`` — create API client and return one-time ``api_key``."""
        return self._client.post("/api/open-api/clients", json_body=dict(payload)).data

    def list_clients(
        self,
        *,
        tenant_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """``GET /api/open-api/clients`` — list masked API clients."""
        params = {"tenant_id": tenant_id, "limit": limit, "offset": offset}
        return self._client.get("/api/open-api/clients", params=params).data

    def get_client(self, client_id: str) -> dict[str, Any]:
        """``GET /api/open-api/clients/{client_id}`` — get single API client details."""
        return self._client.get(f"/api/open-api/clients/{client_id}").data

    def rotate_client_key(self, client_id: str) -> dict[str, Any]:
        """``POST /api/open-api/clients/{client_id}/rotate`` — rotate API key immediately."""
        return self._client.post(f"/api/open-api/clients/{client_id}/rotate").data

    def revoke_client(self, client_id: str) -> dict[str, Any]:
        """``POST /api/open-api/clients/{client_id}/revoke`` — revoke API client immediately."""
        return self._client.post(f"/api/open-api/clients/{client_id}/revoke").data

    def list_audit_logs(
        self,
        *,
        client_id: str | None = None,
        source_code: str | None = None,
        request_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """``GET /api/open-api/audit-logs`` — query redacted Open API audit logs."""
        params = {
            "client_id": client_id,
            "source_code": source_code,
            "request_id": request_id,
            "limit": limit,
            "offset": offset,
        }
        return self._client.get("/api/open-api/audit-logs", params=params).data

    def list_mappings(
        self,
        *,
        tenant_id: str | None = None,
        resource_type: str | None = None,
        source_code: str | None = None,
        external_id: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """``GET /api/open-api/mappings`` — query external resource mappings."""
        params = {
            "tenant_id": tenant_id,
            "resource_type": resource_type,
            "source_code": source_code,
            "external_id": external_id,
            "limit": limit,
            "offset": offset,
        }
        return self._client.get("/api/open-api/mappings", params=params).data

    def list_import_jobs(
        self,
        *,
        tenant_id: str | None = None,
        source_code: str | None = None,
        resource_type: str | None = None,
        status: str | None = None,
        dry_run: bool | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> dict[str, Any]:
        """``GET /api/open-api/import-jobs`` — query import jobs across all clients."""
        params = {
            "tenant_id": tenant_id,
            "source_code": source_code,
            "resource_type": resource_type,
            "status": status,
            "dry_run": dry_run,
            "limit": limit,
            "offset": offset,
        }
        return self._client.get("/api/open-api/import-jobs", params=params).data

    def get_import_job_items(
        self,
        batch_id: str,
        *,
        action: str | None = None,
        limit: int = 100,
        offset: int = 0,
    ) -> dict[str, Any]:
        """``GET /api/open-api/import-jobs/{batch_id}/items`` — query redacted job summary and items."""
        params = {"action": action, "limit": limit, "offset": offset}
        return self._client.get(f"/api/open-api/import-jobs/{batch_id}/items", params=params).data


class _DomainNamespace:
    """Base helper for Nexora platform API domains."""

    def __init__(self, client: NexoraClient, domain_name: str) -> None:
        self._client = client
        self._domain_name = domain_name

    def call(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        data: bytes | str | Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        form_fields: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> APIResponse:
        """Invoke any route belonging to this domain using its full mounted path."""
        return self._client.request(
            method,
            path,
            params=params,
            json_body=json_body,
            data=data,
            files=files,
            form_fields=form_fields,
            headers=headers,
        )

    def __repr__(self) -> str:
        return f"<NexoraDomain {self._domain_name!r}>"


class _SystemDomain(_DomainNamespace):
    def health(self) -> Any:
        return self._client.get("/api/health").data

    def list_users(self, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get("/api/users", params=params).data


class _AssetsDCIMDomain(_DomainNamespace):
    def list_assets(self, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get("/api/assets", params=params).data

    def list_sites(self, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get("/api/sites", params=params).data

    def list_racks(self, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get("/api/racks", params=params).data


class _NetworkIPAMDomain(_DomainNamespace):
    def list_devices(self, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get("/api/devices", params=params).data

    def list_subnets(self, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get("/api/ipam/subnets", params=params).data


class _MonitoringAlertsDomain(_DomainNamespace):
    def list_alerts(self, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get("/api/alerts", params=params).data

    def list_alert_rules(self, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get("/api/alert-rules", params=params).data


class _AutomationConfigDomain(_DomainNamespace):
    def list_playbooks(self, *, params: Mapping[str, Any] | None = None) -> Any:
        return self._client.get("/api/playbooks", params=params).data

    def playbook_ws_url(self, execution_id: str, *, params: Mapping[str, Any] | None = None) -> str:
        return self._client.ws_url(f"/api/ws/playbook/{execution_id}", params=params)


class _OpsAIDomain(_DomainNamespace):
    def chat(self, json_body: Mapping[str, Any]) -> Any:
        return self._client.post("/api/v1/ai/chat", json_body=dict(json_body)).data

    def chat_stream(self, json_body: Mapping[str, Any]) -> Iterator[dict[str, Any]]:
        return self._client.stream_sse("POST", "/api/v1/ai/chat-stream", json_body=dict(json_body))


class NexoraClient:
    """Zero-dependency client for Nexora Platform APIs (``/api/*``, ``/api/open-api/*``, ``/api/v1/ai/*``)."""

    def __init__(
        self,
        base_url: str,
        token: str | None = None,
        *,
        timeout: float = 30.0,
        max_retries: int = 2,
        verify_ssl: bool = True,
        default_headers: Mapping[str, str] | None = None,
    ) -> None:
        self._transport = HTTPTransport(
            base_url,
            token=token,
            timeout=timeout,
            max_retries=max_retries,
            verify_ssl=verify_ssl,
            default_headers=default_headers,
        )
        self.open_api_admin = _OpenAPIAdminNamespace(self)
        self.system = _SystemDomain(self, "system")
        self.assets_dcim = _AssetsDCIMDomain(self, "assets-dcim")
        self.network_ipam = _NetworkIPAMDomain(self, "network-ipam")
        self.monitoring_alerts = _MonitoringAlertsDomain(self, "monitoring-alerts")
        self.automation_config = _AutomationConfigDomain(self, "automation-config")
        self.ops_ai = _OpsAIDomain(self, "ops-ai")

    @property
    def base_url(self) -> str:
        return self._transport.base_url

    @classmethod
    def login(
        cls,
        base_url: str,
        username: str,
        password: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 2,
        verify_ssl: bool = True,
        login_path: str = "/api/login",
        extra_fields: Mapping[str, Any] | None = None,
    ) -> NexoraClient:
        """Authenticate via ``POST /api/login`` and return a token-bearing ``NexoraClient``."""
        client = cls(
            base_url,
            token=None,
            timeout=timeout,
            max_retries=max_retries,
            verify_ssl=verify_ssl,
        )
        payload: dict[str, Any] = {"username": username, "password": password}
        if extra_fields:
            payload.update(extra_fields)
        resp = client.post(login_path, json_body=payload)
        data = resp.data if isinstance(resp.data, dict) else {}
        if data.get("mfa_required"):
            raise NexoraAPIError(
                "MFA verification is required to complete login.",
                status_code=resp.status_code,
                code="MFA_REQUIRED",
                request_id=resp.request_id,
                details=[{"field": "temp_token", "code": "MFA_REQUIRED", "message": str(data.get("temp_token") or "")}],
            )
        token = data.get("token") or data.get("access_token")
        if not token:
            raise NexoraAPIError(
                "Login response did not contain a session token.",
                status_code=resp.status_code,
                code="TOKEN_MISSING",
                request_id=resp.request_id,
            )
        client._transport.set_token(str(token))
        return client

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        data: bytes | str | Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        form_fields: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        compress: bool = False,
        timeout: float | None = None,
    ) -> APIResponse:
        return self._transport.request(
            method,
            path,
            params=params,
            json_body=json_body,
            data=data,
            files=files,
            form_fields=form_fields,
            headers=headers,
            compress=compress,
            timeout=timeout,
        )

    def get(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> APIResponse:
        return self.request("GET", path, params=params, headers=headers)

    def post(
        self,
        path: str,
        *,
        json_body: Any = None,
        params: Mapping[str, Any] | None = None,
        data: bytes | str | Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        form_fields: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        compress: bool = False,
    ) -> APIResponse:
        return self.request(
            "POST",
            path,
            params=params,
            json_body=json_body,
            data=data,
            files=files,
            form_fields=form_fields,
            headers=headers,
            compress=compress,
        )

    def put(
        self,
        path: str,
        *,
        json_body: Any = None,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> APIResponse:
        return self.request("PUT", path, params=params, json_body=json_body, headers=headers)

    def patch(
        self,
        path: str,
        *,
        json_body: Any = None,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> APIResponse:
        return self.request("PATCH", path, params=params, json_body=json_body, headers=headers)

    def delete(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
    ) -> APIResponse:
        return self.request("DELETE", path, params=params, json_body=json_body, headers=headers)

    def head(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
    ) -> APIResponse:
        return self.request("HEAD", path, params=params, headers=headers)

    def stream_sse(
        self,
        method: str,
        path: str,
        *,
        json_body: Any = None,
        params: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Stream Server-Sent Events from ``path`` as parsed event dictionaries."""
        return self._transport.stream_sse(
            method,
            path,
            params=params,
            json_body=json_body,
            headers=headers,
            timeout=timeout,
        )

    def ws_url(self, path: str, *, params: Mapping[str, Any] | None = None) -> str:
        """Build a WebSocket URL (``ws://``/``wss://``) for use with any WebSocket client."""
        return self._transport.ws_url(path, params=params)

    def __repr__(self) -> str:
        token_state = "***REDACTED***" if self._transport.has_token else None
        return f"NexoraClient(base_url={self.base_url!r}, token={token_state!r})"
