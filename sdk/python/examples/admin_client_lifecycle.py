"""Example 05: Admin-plane Open API client lifecycle (create, inspect, rotate, revoke, audit)."""
from __future__ import annotations

import os

from nexora_sdk import NexoraClient


def main() -> None:
    base_url = os.getenv("NEXORA_BASE_URL", "https://198.51.100.10")
    admin_token = os.getenv("NEXORA_TOKEN", "<admin_jwt>")
    client = NexoraClient(base_url=base_url, token=admin_token)

    # 1. Create a scoped read-only client (plaintext api_key returned ONCE)
    created = client.open_api_admin.create_client(
        {
            "name": "zabbix-sync-readonly",
            "tenant_id": "tenant-default",
            "source_code": "zabbix_prod",
            "scopes": ["assets:read", "master_data:read", "credentials:read"],
            "allowed_site_ids": ["site_dc1"],
            "writable_fields": [],
            "rate_limit_rpm": 120,
            "max_active_jobs": 2,
            "allowed_cidrs": ["198.51.100.10/32"],
            "expires_at": "2027-12-31T23:59:59Z",
        }
    )
    client_id = created["data"]["client"]["id"]
    print("Created client:", client_id, "prefix:", created["data"]["client"]["key_prefix"])

    # 2. List & inspect
    clients = client.open_api_admin.list_clients(limit=50, offset=0)
    detail = client.open_api_admin.get_client(client_id)
    print("Total listed:", len(clients["data"]), "active:", detail["data"]["is_active"])

    # 3. Rotate key (old key revoked immediately)
    rotated = client.open_api_admin.rotate_client_key(client_id)
    print("Rotated prefix:", rotated["data"]["client"]["key_prefix"])

    # 4. Audit logs, external mappings, and import jobs
    logs = client.open_api_admin.list_audit_logs(client_id=client_id, limit=20)
    mappings = client.open_api_admin.list_mappings(resource_type="asset", source_code="zabbix_prod", limit=20)
    jobs = client.open_api_admin.list_import_jobs(resource_type="asset", limit=20)
    print(f"Logs: {len(logs['data'])}, Mappings: {len(mappings['data'])}, Jobs: {len(jobs['data'])}")

    # 5. Revoke client
    revoked = client.open_api_admin.revoke_client(client_id)
    print("Revoked at:", revoked["data"]["revoked_at"])


if __name__ == "__main__":
    main()
