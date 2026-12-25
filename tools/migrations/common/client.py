"""Shared HTTP client SDK for Nexora Open Platform API v1."""
from __future__ import annotations

from email.utils import parsedate_to_datetime
import gzip
import json
import time
from typing import Any, Callable, Iterator, Mapping, Sequence
import uuid

import httpx

from .reporting import redact_string

MAX_BATCH_ITEMS = 200
TERMINAL_JOB_STATUSES: frozenset[str] = frozenset(
    {"completed", "partial_failed", "failed", "cancelled", "completed_with_errors"}
)
_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({429, 500, 502, 503, 504})


class NexoraAPIError(RuntimeError):
    """Structured error raised on non-2xx responses from Nexora Open API v1."""

    def __init__(
        self,
        *,
        status_code: int,
        code: str,
        message: str,
        request_id: str = "",
        details: Sequence[Mapping[str, Any]] = (),
        retry_after: float | None = None,
    ) -> None:
        self.status_code = int(status_code)
        self.code = str(code or "HTTP_ERROR")
        self.message = redact_string(str(message or "Request failed."))
        self.request_id = str(request_id or "")
        self.details = [dict(d) for d in details]
        self.retry_after = retry_after
        super().__init__(f"[{self.status_code} {self.code}] {self.message} (request_id={self.request_id})")


def parse_retry_after(header_value: str | None) -> float | None:
    """Parse HTTP Retry-After header (seconds or HTTP-date) into non-negative float seconds."""
    if not header_value:
        return None
    raw = header_value.strip()
    if not raw:
        return None
    try:
        return max(0.0, float(raw))
    except ValueError:
        pass
    try:
        dt = parsedate_to_datetime(raw)
        return max(0.0, dt.timestamp() - time.time())
    except Exception:
        return None


def chunk_items(items: Sequence[Mapping[str, Any]], batch_size: int = MAX_BATCH_ITEMS) -> list[list[dict[str, Any]]]:
    """Split items into chunks respecting the Open API v1 max batch limit (1..200)."""
    size = int(batch_size)
    if size < 1 or size > MAX_BATCH_ITEMS:
        raise ValueError(f"batch_size must be between 1 and {MAX_BATCH_ITEMS}, got {batch_size}")
    return [[dict(item) for item in items[i : i + size]] for i in range(0, len(items), size)]


def _normalize_api_base(base_url: str) -> str:
    trimmed = base_url.strip().rstrip("/")
    if not trimmed:
        raise ValueError("base_url is required")
    if trimmed.endswith("/api/v1"):
        return trimmed
    return f"{trimmed}/api/v1"


class NexoraOpenAPIClient:
    """HTTP client targeting Nexora Open API v1 (/api/v1/...).

    Features:
    - Bearer API key authentication (never logged or included in error messages)
    - X-Request-Id tracing header on every request
    - Idempotency-Key (UUIDv4) on all write POSTs
    - Optional Content-Encoding: gzip on batch POST requests
    - Retry/backoff respecting Retry-After on 429 and 5xx
    - /me preflight & scope verification
    - Cursor pagination helper
    - Async import job polling, item listing, and in-place retry
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 4,
        backoff_base: float = 0.5,
        backoff_max: float = 30.0,
        use_gzip: bool = True,
        http_client: httpx.Client | None = None,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key or not api_key.strip():
            raise ValueError("api_key is required")
        self.base_url = _normalize_api_base(base_url)
        self._api_key = api_key.strip()
        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))
        self.backoff_base = max(0.0, float(backoff_base))
        self.backoff_max = max(0.1, float(backoff_max))
        self.use_gzip = bool(use_gzip)
        self._sleep = sleep_fn
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(timeout=self.timeout)

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> "NexoraOpenAPIClient":
        return self

    def __exit__(self, *args: Any) -> None:
        self.close()

    def _build_url(self, path: str) -> str:
        clean_path = path if path.startswith("/") else f"/{path}"
        if clean_path.startswith("/api/v1/"):
            return f"{self.base_url[:-len('/api/v1')]}{clean_path}"
        return f"{self.base_url}{clean_path}"

    def _request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Mapping[str, Any] | None = None,
        idempotency_key: str | None = None,
        request_id: str | None = None,
        compress_gzip: bool = False,
        extra_headers: Mapping[str, str] | None = None,
    ) -> httpx.Response:
        url = self._build_url(path)
        req_id = request_id or f"req_{uuid.uuid4().hex[:16]}"
        headers: dict[str, str] = {
            "Authorization": f"Bearer {self._api_key}",
            "X-Request-Id": req_id,
            "Accept": "application/json",
        }
        if idempotency_key:
            headers["Idempotency-Key"] = idempotency_key
        if extra_headers:
            headers.update(extra_headers)

        content: bytes | None = None
        if json_body is not None:
            raw_bytes = json.dumps(json_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            headers["Content-Type"] = "application/json"
            if compress_gzip:
                content = gzip.compress(raw_bytes)
                headers["Content-Encoding"] = "gzip"
            else:
                content = raw_bytes

        clean_params = {k: v for k, v in (params or {}).items() if v is not None} or None

        attempt = 0
        while True:
            try:
                response = self._client.request(
                    method=method.upper(),
                    url=url,
                    params=clean_params,
                    headers=headers,
                    content=content,
                )
            except (httpx.TimeoutException, httpx.NetworkError) as exc:
                if attempt >= self.max_retries:
                    raise NexoraAPIError(
                        status_code=0,
                        code="NETWORK_ERROR",
                        message=f"Network error calling {method.upper()} {path}: {type(exc).__name__}",
                        request_id=req_id,
                    ) from exc
                delay = min(self.backoff_max, self.backoff_base * (2**attempt))
                self._sleep(delay)
                attempt += 1
                continue

            if response.status_code in _RETRYABLE_STATUS_CODES and attempt < self.max_retries:
                retry_after = parse_retry_after(response.headers.get("Retry-After"))
                delay = (
                    retry_after
                    if retry_after is not None
                    else min(self.backoff_max, self.backoff_base * (2**attempt))
                )
                self._sleep(delay)
                attempt += 1
                continue

            if response.status_code >= 400:
                self._raise_api_error(response, fallback_request_id=req_id)

            return response

    def _raise_api_error(self, response: httpx.Response, *, fallback_request_id: str) -> None:
        resp_req_id = response.headers.get("X-Request-Id") or fallback_request_id
        retry_after = parse_retry_after(response.headers.get("Retry-After"))
        code = "HTTP_ERROR"
        message = f"HTTP {response.status_code} error"
        details: list[dict[str, Any]] = []
        try:
            body = response.json()
            if isinstance(body, Mapping):
                code = str(body.get("code") or code)
                message = str(body.get("message") or message)
                resp_req_id = str(body.get("request_id") or resp_req_id)
                raw_details = body.get("details")
                if isinstance(raw_details, list):
                    details = [dict(d) for d in raw_details if isinstance(d, Mapping)]
        except Exception:
            if response.text:
                message = response.text[:300]
        raise NexoraAPIError(
            status_code=response.status_code,
            code=code,
            message=message,
            request_id=resp_req_id,
            details=details,
            retry_after=retry_after,
        )

    # ------------------------------------------------------------------
    # Preflight & Read endpoints
    # ------------------------------------------------------------------

    def get_me(self) -> dict[str, Any]:
        """Call GET /api/v1/me to verify API key identity, source, and scopes."""
        return self._request("GET", "/me").json()

    def check_scopes(
        self,
        required_scopes: Sequence[str],
        *,
        me: Mapping[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Verify the client holds all required scopes; raises NexoraAPIError on missing scope."""
        identity = dict(me) if me is not None else self.get_me()
        granted = set(identity.get("scopes") or [])
        missing = [scope for scope in required_scopes if scope not in granted]
        if missing:
            raise NexoraAPIError(
                status_code=403,
                code="INSUFFICIENT_SCOPE",
                message=f"API client lacks required scope(s): {', '.join(missing)}",
                details=[{"field": "scopes", "code": "MISSING_SCOPE", "message": s} for s in missing],
            )
        return identity

    def iter_cursor_pages(
        self,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        limit: int = 50,
    ) -> Iterator[dict[str, Any]]:
        """Iterate all items across opaque cursor-paginated Open API v1 list endpoints."""
        cursor: str | None = None
        seen_cursors: set[str] = set()
        while True:
            query = dict(params or {})
            query["limit"] = max(1, min(200, int(limit)))
            if cursor:
                query["cursor"] = cursor
            page = self._request("GET", path, params=query).json()
            for item in page.get("items") or []:
                yield item
            if not page.get("has_more"):
                break
            next_cursor = page.get("next_cursor")
            if not next_cursor or next_cursor in seen_cursors:
                break
            seen_cursors.add(str(next_cursor))
            cursor = str(next_cursor)

    def list_assets(self, **params: Any) -> Iterator[dict[str, Any]]:
        return self.iter_cursor_pages("/assets", params=params)

    def list_sites(self, **params: Any) -> Iterator[dict[str, Any]]:
        return self.iter_cursor_pages("/sites", params=params)

    def list_racks(self, **params: Any) -> Iterator[dict[str, Any]]:
        return self.iter_cursor_pages("/racks", params=params)

    def list_tags(self, **params: Any) -> Iterator[dict[str, Any]]:
        return self.iter_cursor_pages("/tags", params=params)

    def list_credentials(self, **params: Any) -> Iterator[dict[str, Any]]:
        return self.iter_cursor_pages("/credentials", params=params)

    # ------------------------------------------------------------------
    # Batch Upsert endpoints (202 Accepted)
    # ------------------------------------------------------------------

    def _submit_batch(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        idem_key = idempotency_key or str(uuid.uuid4())
        resp = self._request(
            "POST",
            path,
            json_body=payload,
            idempotency_key=idem_key,
            compress_gzip=self.use_gzip,
        )
        body = resp.json()
        retry_after = parse_retry_after(resp.headers.get("Retry-After"))
        if retry_after is not None:
            body["_retry_after"] = retry_after
        if resp.headers.get("Location"):
            body["_location"] = resp.headers["Location"]
        body["_idempotency_key"] = idem_key
        return body

    def batch_upsert_sites(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        dry_run: bool = True,
        on_conflict: str = "update",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        return self._submit_batch(
            "/sites/batch-upsert",
            {"dry_run": bool(dry_run), "on_conflict": on_conflict, "items": [dict(i) for i in items]},
            idempotency_key=idempotency_key,
        )

    def batch_upsert_racks(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        dry_run: bool = True,
        on_conflict: str = "update",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        return self._submit_batch(
            "/racks/batch-upsert",
            {"dry_run": bool(dry_run), "on_conflict": on_conflict, "items": [dict(i) for i in items]},
            idempotency_key=idempotency_key,
        )

    def batch_upsert_tags(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        dry_run: bool = True,
        on_conflict: str = "update",
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        return self._submit_batch(
            "/tags/batch-upsert",
            {"dry_run": bool(dry_run), "on_conflict": on_conflict, "items": [dict(i) for i in items]},
            idempotency_key=idempotency_key,
        )

    def batch_upsert_assets(
        self,
        items: Sequence[Mapping[str, Any]],
        *,
        dry_run: bool = True,
        on_conflict: str = "update",
        enrollment_mode: str = "inventory_only",
        auto_create_tags: bool = False,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        return self._submit_batch(
            "/assets/batch-upsert",
            {
                "dry_run": bool(dry_run),
                "on_conflict": on_conflict,
                "enrollment_mode": enrollment_mode,
                "auto_create_tags": bool(auto_create_tags),
                "items": [dict(i) for i in items],
            },
            idempotency_key=idempotency_key,
        )

    # ------------------------------------------------------------------
    # Import Job polling, items listing, and retry
    # ------------------------------------------------------------------

    def get_import_job(self, batch_id: str) -> dict[str, Any]:
        return self._request("GET", f"/import-jobs/{batch_id}").json()

    def iter_import_job_items(
        self,
        batch_id: str,
        *,
        action: str | None = None,
        stage: str | None = None,
        limit: int = 200,
    ) -> Iterator[dict[str, Any]]:
        return self.iter_cursor_pages(
            f"/import-jobs/{batch_id}/items",
            params={"action": action, "stage": stage},
            limit=limit,
        )

    def retry_import_job(self, batch_id: str, *, idempotency_key: str | None = None) -> dict[str, Any]:
        idem_key = idempotency_key or str(uuid.uuid4())
        resp = self._request("POST", f"/import-jobs/{batch_id}/retry", idempotency_key=idem_key)
        body = resp.json()
        retry_after = parse_retry_after(resp.headers.get("Retry-After"))
        if retry_after is not None:
            body["_retry_after"] = retry_after
        return body

    def wait_for_import_job(
        self,
        batch_id: str,
        *,
        poll_interval: float = 1.0,
        timeout: float = 300.0,
        initial_delay: float | None = None,
    ) -> dict[str, Any]:
        """Poll GET /import-jobs/{batch_id} until terminal status or timeout."""
        deadline = time.monotonic() + float(timeout)
        if initial_delay is not None and initial_delay > 0:
            self._sleep(min(float(initial_delay), max(0.0, deadline - time.monotonic())))

        while True:
            detail = self.get_import_job(batch_id)
            status = str(detail.get("status") or "").lower()
            if status in TERMINAL_JOB_STATUSES:
                return detail
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(f"Import job {batch_id} did not complete within {timeout}s (status={status!r})")
            self._sleep(min(float(poll_interval), remaining))
