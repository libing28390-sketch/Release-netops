"""Machine API Key authentication, authorization, CIDR filtering, and per-client rate limiting."""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import hmac
import ipaddress
import json
import math
import os
import secrets
import threading
import time
from typing import Any, Iterable, Mapping

from fastapi import Depends, Request

API_KEY_PREFIX = "nxk_live_"
DEFAULT_RATE_LIMIT_RPM = 120
DEFAULT_MAX_ACTIVE_JOBS = 2

VALID_SCOPES: frozenset[str] = frozenset(
    {
        "assets:read",
        "assets:write",
        "assets:delete",
        "master_data:read",
        "master_data:write",
        "master_data:delete",
        "tags:create",
        "credentials:read",
        "credentials:bind",
        "identify:trigger",
        "monitor:enroll",
        "import_jobs:read",
        "import_jobs:write",
    }
)


class OpenAPIError(Exception):
    """Structured error mapped to the RFC 9457-aligned error envelope."""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        *,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = int(status_code)
        self.code = str(code)
        self.message = str(message)
        self.details = list(details or [])
        self.headers = dict(headers or {})


@dataclass(frozen=True)
class RateLimitResult:
    allowed: bool
    limit: int
    remaining: int
    reset_epoch: int
    retry_after: int = 0

    def headers(self) -> dict[str, str]:
        hdrs = {
            "X-RateLimit-Limit": str(self.limit),
            "X-RateLimit-Remaining": str(max(0, self.remaining)),
            "X-RateLimit-Reset": str(self.reset_epoch),
        }
        if not self.allowed:
            hdrs["Retry-After"] = str(max(1, self.retry_after))
        return hdrs


@dataclass(frozen=True)
class OpenAPIClientContext:
    id: str
    public_id: str
    name: str
    tenant_id: str
    source_code: str
    key_prefix: str
    scopes: frozenset[str]
    allowed_site_ids: frozenset[str]
    writable_fields: frozenset[str]
    rate_limit_rpm: int
    max_active_jobs: int
    allowed_cidrs: tuple[str, ...]
    is_active: bool
    expires_at: str | None = None
    revoked_at: str | None = None


def _parse_json_str_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        raw = value.strip()
        if not raw:
            return []
        try:
            parsed = json.loads(raw)
        except Exception:
            return [raw]
        value = parsed
    if isinstance(value, (list, tuple, set, frozenset)):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def client_context_from_record(record: Mapping[str, Any]) -> OpenAPIClientContext:
    raw_id = str(record.get("id") or "")
    return OpenAPIClientContext(
        id=raw_id,
        public_id=str(record.get("public_id") or raw_id),
        name=str(record.get("name") or ""),
        tenant_id=str(record.get("tenant_id") or "tenant-default"),
        source_code=str(record.get("source_code") or ""),
        key_prefix=str(record.get("key_prefix") or ""),
        scopes=frozenset(_parse_json_str_list(record.get("scopes"))),
        allowed_site_ids=frozenset(_parse_json_str_list(record.get("allowed_site_ids"))),
        writable_fields=frozenset(_parse_json_str_list(record.get("writable_fields"))),
        rate_limit_rpm=max(1, int(record.get("rate_limit_rpm") or DEFAULT_RATE_LIMIT_RPM)),
        max_active_jobs=max(1, int(record.get("max_active_jobs") or DEFAULT_MAX_ACTIVE_JOBS)),
        allowed_cidrs=tuple(_parse_json_str_list(record.get("allowed_cidrs"))),
        is_active=bool(record.get("is_active", True)),
        expires_at=str(record["expires_at"]) if record.get("expires_at") else None,
        revoked_at=str(record["revoked_at"]) if record.get("revoked_at") else None,
    )


def hash_api_key(raw_key: str) -> str:
    """Compute irreversible SHA-256 (or peppered HMAC-SHA256) hex digest for an API key."""
    pepper = os.environ.get("OPEN_API_KEY_PEPPER", "").strip()
    raw_bytes = raw_key.encode("utf-8")
    if pepper:
        return hmac.new(pepper.encode("utf-8"), raw_bytes, hashlib.sha256).hexdigest()
    return hashlib.sha256(raw_bytes).hexdigest()


def generate_api_key(prefix: str = API_KEY_PREFIX) -> tuple[str, str, str]:
    """Generate (raw_key, display_prefix, irreversible_hash)."""
    token = secrets.token_urlsafe(32)
    raw_key = f"{prefix}{token}"
    key_prefix = raw_key[: len(prefix) + 8]
    return raw_key, key_prefix, hash_api_key(raw_key)


def verify_api_key(raw_key: str, stored_hash: str) -> bool:
    if not raw_key or not stored_hash:
        return False
    return hmac.compare_digest(hash_api_key(raw_key), str(stored_hash))


def _parse_utc_timestamp(value: str | None) -> datetime | None:
    if not value:
        return None
    text = str(value).strip()
    if not text:
        return None
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def is_ip_allowed(client_ip: str | None, allowed_cidrs: Iterable[str]) -> bool:
    cidrs = [str(c).strip() for c in allowed_cidrs if str(c).strip()]
    if not cidrs:
        return True
    if not client_ip:
        return False
    try:
        addr = ipaddress.ip_address(client_ip.strip())
    except ValueError:
        return False
    for cidr in cidrs:
        try:
            net = ipaddress.ip_network(cidr, strict=False)
            if addr in net:
                return True
        except ValueError:
            continue
    return False


def extract_client_ip(request: Request) -> str:
    forwarded = request.headers.get("x-forwarded-for", "").strip()
    if forwarded:
        first = forwarded.split(",")[0].strip()
        if first:
            return first
    if request.client and request.client.host:
        return str(request.client.host)
    return ""


class ClientRateLimiter:
    """Thread-safe per-client sliding-window (60s) RPM rate limiter."""

    def __init__(self, window_seconds: float = 60.0) -> None:
        self.window_seconds = float(window_seconds)
        self._lock = threading.Lock()
        self._buckets: dict[str, deque[float]] = {}

    def check_and_consume(
        self,
        client_id: str,
        limit_rpm: int,
        *,
        now: float | None = None,
    ) -> RateLimitResult:
        limit = max(1, int(limit_rpm))
        ts = time.time() if now is None else float(now)
        cutoff = ts - self.window_seconds
        with self._lock:
            bucket = self._buckets.setdefault(client_id, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= limit:
                oldest = bucket[0]
                reset_ts = oldest + self.window_seconds
                retry_after = max(1, int(math.ceil(reset_ts - ts)))
                return RateLimitResult(
                    allowed=False,
                    limit=limit,
                    remaining=0,
                    reset_epoch=int(math.ceil(reset_ts)),
                    retry_after=retry_after,
                )
            bucket.append(ts)
            oldest = bucket[0]
            reset_ts = oldest + self.window_seconds
            return RateLimitResult(
                allowed=True,
                limit=limit,
                remaining=max(0, limit - len(bucket)),
                reset_epoch=int(math.ceil(reset_ts)),
                retry_after=0,
            )

    def reset(self, client_id: str | None = None) -> None:
        with self._lock:
            if client_id is None:
                self._buckets.clear()
            else:
                self._buckets.pop(client_id, None)


def authenticate_api_key_request(request: Request) -> OpenAPIClientContext:
    """FastAPI dependency: enforce machine API Key auth (never user JWT), revocation, expiry, CIDR, and rate limit."""
    auth_header = request.headers.get("authorization", "").strip()
    if not auth_header.startswith("Bearer "):
        raise OpenAPIError(
            401,
            "UNAUTHORIZED",
            "Missing or invalid Authorization Bearer API key.",
        )
    raw_key = auth_header[len("Bearer ") :].strip()
    if not raw_key or not raw_key.startswith(API_KEY_PREFIX):
        # Explicitly reject user JWT/session tokens or malformed keys.
        raise OpenAPIError(
            401,
            "INVALID_API_KEY",
            "Invalid API key format; machine API key required.",
        )

    repo = request.app.state.open_api_repo
    rate_limiter: ClientRateLimiter = request.app.state.open_api_rate_limiter
    key_hash = hash_api_key(raw_key)
    record = repo.get_client_by_key_hash(key_hash)
    if not record or not verify_api_key(raw_key, str(record.get("key_hash") or "")):
        raise OpenAPIError(401, "INVALID_API_KEY", "API key is invalid.")

    client = client_context_from_record(record)
    # Attach client context early for audit logging even on subsequent 401/403/429.
    request.state.open_api_client = client

    if not client.is_active or client.revoked_at is not None:
        raise OpenAPIError(401, "API_KEY_REVOKED", "API key has been revoked or disabled.")

    if client.expires_at:
        try:
            expires_dt = _parse_utc_timestamp(client.expires_at)
        except ValueError:
            expires_dt = None
        if expires_dt is not None and expires_dt <= datetime.now(timezone.utc):
            raise OpenAPIError(401, "API_KEY_EXPIRED", "API key has expired.")

    client_ip = extract_client_ip(request)
    if not is_ip_allowed(client_ip, client.allowed_cidrs):
        raise OpenAPIError(403, "IP_NOT_ALLOWED", "Client IP address is not in allowed CIDRs.")

    rl = rate_limiter.check_and_consume(client.id, client.rate_limit_rpm)
    request.state.open_api_rate_limit = rl
    if not rl.allowed:
        raise OpenAPIError(
            429,
            "RATE_LIMIT_EXCEEDED",
            "API client rate limit exceeded.",
            headers=rl.headers(),
        )

    try:
        repo.touch_client_last_used(client.id)
    except Exception:
        pass

    return client


def require_scope(*required_scopes: str):
    """Dependency requiring that the authenticated API client holds all specified scopes."""

    def _dependency(client: OpenAPIClientContext = Depends(authenticate_api_key_request)) -> OpenAPIClientContext:
        missing = [scope for scope in required_scopes if scope not in client.scopes]
        if missing:
            raise OpenAPIError(
                403,
                "INSUFFICIENT_SCOPE",
                "API client lacks required scope.",
                details=[{"field": "scopes", "code": "MISSING_SCOPE", "message": f"Missing scope: {s}"} for s in missing],
            )
        return client

    return Depends(_dependency)


def ensure_site_allowed(client: OpenAPIClientContext, site_id: str | None) -> None:
    if not client.allowed_site_ids:
        return
    clean_site = str(site_id or "").strip()
    if not clean_site or clean_site not in client.allowed_site_ids:
        raise OpenAPIError(
            403,
            "SITE_ACCESS_DENIED",
            "Requested site is outside the API client's authorized site scope.",
        )


def resolve_allowed_site_ids(client: OpenAPIClientContext, requested_site_id: str | None = None) -> tuple[str, ...] | None:
    """Return effective site_id filter tuple, or None when unrestricted. Raises 403 on out-of-scope explicit request."""
    clean_req = str(requested_site_id or "").strip()
    if clean_req:
        ensure_site_allowed(client, clean_req)
        return (clean_req,)
    if client.allowed_site_ids:
        return tuple(sorted(client.allowed_site_ids))
    return None


def ensure_fields_writable(client: OpenAPIClientContext, fields: Iterable[str]) -> None:
    """Check that all target fields are in the client's writable_fields allowlist."""
    forbidden = [f for f in fields if f not in client.writable_fields]
    if forbidden:
        raise OpenAPIError(
            422,
            "FIELD_NOT_WRITABLE",
            "One or more fields are not writable by this API client.",
            details=[
                {"field": f, "code": "FIELD_NOT_WRITABLE", "message": f"Field '{f}' is not in writable_fields."}
                for f in forbidden
            ],
        )
