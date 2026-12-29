# Nexora Python SDK (`nexora-sdk`)

**Zero third-party runtime dependency** Python 3.10+ SDK for Nexora — designed to run out of the box in air-gapped enterprise NetOps networks using only the Python standard library (`urllib.request`, `gzip`, `ssl`, `json`, `uuid`).

Provides two strictly separated clients matching Nexora's dual-plane architecture:
- **`NexoraOpenClient`** — Data-plane Open Platform API v1 (`/api/v1/*`, **20 routes**), authenticated with machine API keys (`nxk_live_*`).
- **`NexoraClient`** — Platform & Admin APIs (`/api/*`, `/api/open-api/*` **9 routes**, `/api/v1/ai/*`), authenticated with user/admin session JWTs (including `NexoraClient.login(...)`, multipart upload, SSE streaming, and `ws_url()`).

---

## Installation

```bash
pip install -e sdk/python
```

No external packages (`requests`, `httpx`, `pydantic`, etc.) are required at runtime.

---

## Quickstart: Open Platform API v1 (`NexoraOpenClient`)

```python
from nexora_sdk import NexoraAPIError, NexoraOpenClient

client = NexoraOpenClient(
    base_url="https://<nexora-host>",
    api_key="nxk_live_example_token",
)

# 1. Verify identity, scopes, and quotas
me = client.me()
print(me["client_id"], me["scopes"])

# 2. Incremental cursor iteration across all pages
for asset in client.iter_assets(updated_after="2026-12-01T00:00:00Z", page_size=200):
    print(asset["public_id"], asset["hostname"], asset["management_ip"])

# 3. Optimistic-lock PATCH using strong ETag / If-Match
detail, etag = client.get_asset_with_etag("ast_pub_01j8sw01")
updated = client.patch_asset(
    detail["public_id"],
    {"lifecycle_status": "maintenance", "notes": None},
    if_match=etag,
)
print(updated["action"], updated["asset"]["version"])
```

---

## Quickstart: Platform & Admin API (`NexoraClient`)

```python
from nexora_sdk import NexoraClient

# Option A: reuse an existing session JWT
client = NexoraClient(base_url="https://<nexora-host>", token="<jwt_token>")

# Option B: authenticate with username/password (POST /api/login)
# client = NexoraClient.login("https://<nexora-host>", "admin", "<password>")

# Generic verb helpers across all mounted domains
health = client.get("/api/health").data
assets = client.get("/api/assets", params={"limit": 20}).data

# Admin-plane Open API client governance (/api/open-api/*)
clients = client.open_api_admin.list_clients(limit=50)

# Server-Sent Events (SSE)
for event in client.stream_sse("POST", "/api/v1/ai/chat-stream", json_body={"message": "summary"}):
    print(event["event"], event["data"])

# WebSocket URL builder (connect with any standard WS library)
ws_endpoint = client.ws_url("/api/ws/playbook/exec_01j8abc")
print(ws_endpoint)
```

---

## Reliability, Security & Best Practices

| Concern | Built-in SDK Behavior |
|---|---|
| **Request Tracing** | Automatically attaches a unique `X-Request-Id` header if not supplied; surfaces `request_id` on both `APIResponse` and `NexoraAPIError`. |
| **Retries & Backoff** | Respects `Retry-After` on `429`. Applies exponential backoff + jitter on `5xx` and transient network errors (only for safe methods or `POST` requests carrying `Idempotency-Key`). |
| **Idempotency** | `create_asset`, `upsert_asset`, and `batch_upsert_*` enforce valid `Idempotency-Key` headers (auto-generated if omitted). Short-retries `409 IDEMPOTENCY_CONFLICT` / `IDEMPOTENCY_IN_FLIGHT` with the exact same key and payload. |
| **Strong ETag / Optimistic Lock** | `get_asset_with_etag()` returns `(asset, etag)`. `patch_asset(..., if_match=etag)` requires a non-empty `If-Match`. `412 VERSION_CONFLICT` is **never** auto-retried — re-fetch and merge instead. |
| **Optional Gzip Compression** | Pass `compress=True` on large JSON writes (`batch_upsert_*`, `request()`) to send `Content-Encoding: gzip`. |
| **Multipart & Binary** | `post(path, files={...}, form_fields={...})` encodes `multipart/form-data` with stdlib only (also accepts `data={...}` for form fields). Binary responses expose `resp.raw_body` (with `.content` and `.body` aliases). |
| **Token Redaction** | API keys (`nxk_live_*`, `nxk_test_*`) and `Bearer` tokens are automatically redacted in `repr()` and `NexoraAPIError` messages. |
| **SNMP Zero-Plaintext Rule** | `list_credentials(protocol="snmp")` returns masked credential summaries only (`id`, `name`, `protocol`). Map `snmp_credential_id` to downstream Secret Macros / Vault paths — never expect plaintext SNMP secrets from Open API. |

---

## Runnable Examples

All examples read `NEXORA_BASE_URL`, `NEXORA_API_KEY`, and `NEXORA_TOKEN` from environment variables and default to RFC 5737 documentation placeholders:

- [`examples/open_api_01_me_and_master_data.py`](./examples/open_api_01_me_and_master_data.py) — `/api/v1/me` and master data dictionaries (sites, racks, tags, vendors, platforms, asset types, masked SNMP credentials).
- [`examples/open_api_02_incremental_asset_sync.py`](./examples/open_api_02_incremental_asset_sync.py) — Zabbix-style incremental cursor sync with 60s overlap window + zero-plaintext SNMP credential ID mapping.
- [`examples/open_api_03_asset_upsert_and_patch.py`](./examples/open_api_03_asset_upsert_and_patch.py) — idempotent create/upsert + RFC 7396 `PATCH` with strong `ETag` and `412 VERSION_CONFLICT` reload handling.
- [`examples/open_api_04_batch_import_and_retry.py`](./examples/open_api_04_batch_import_and_retry.py) — dry-run + gzip batch upsert (sites/racks/tags/assets), job polling, item error inspection, and in-place retry.
- [`examples/admin_client_lifecycle.py`](./examples/admin_client_lifecycle.py) — admin-plane client create, list, inspect, rotate key, revoke, audit log query, mappings, and import job review.
- [`examples/platform_domains_quickstart.py`](./examples/platform_domains_quickstart.py) — calling all 6 platform domain namespaces, SSE streaming, and `ws_url()`.

---

## Running Tests

```bash
python -m unittest discover -s sdk/python/tests -v
```
