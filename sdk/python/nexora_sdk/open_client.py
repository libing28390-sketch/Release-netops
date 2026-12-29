"""Machine-to-machine client for Nexora Open Platform API v1 (``/api/v1/*``)."""
from __future__ import annotations

import time
import uuid
from typing import Any, Iterator, Mapping

from .errors import NexoraAPIError
from .transport import APIResponse, HTTPTransport

_TERMINAL_JOB_STATUSES = frozenset({"completed", "partial_failed", "failed"})


def _ensure_idempotency_key(idempotency_key: str | None) -> str:
    if idempotency_key is None:
        return f"nxk-{uuid.uuid4().hex}"
    key = idempotency_key.strip()
    if not key:
        raise ValueError("idempotency_key must not be empty.")
    if len(key) > 128 or any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in key):
        raise ValueError("idempotency_key must be 1..128 printable ASCII characters without whitespace.")
    return key


class NexoraOpenClient:
    """Zero-dependency client for all 20 Nexora Open Platform API v1 routes (``/api/v1/*``).

    Authenticates strictly with a machine API key (``nxk_live_*``).
    """

    def __init__(
        self,
        base_url: str,
        api_key: str,
        *,
        timeout: float = 30.0,
        max_retries: int = 3,
        verify_ssl: bool = True,
        default_headers: Mapping[str, str] | None = None,
    ) -> None:
        if not api_key or not str(api_key).strip():
            raise ValueError("api_key is required for NexoraOpenClient.")
        self._transport = HTTPTransport(
            base_url,
            token=str(api_key).strip(),
            timeout=timeout,
            max_retries=max_retries,
            verify_ssl=verify_ssl,
            default_headers=default_headers,
        )

    @property
    def base_url(self) -> str:
        return self._transport.base_url

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
        compress: bool = False,
    ) -> APIResponse:
        """Send an arbitrary request to ``/api/v1/*`` and return the raw ``APIResponse``."""
        return self._transport.request(
            method,
            path,
            params=params,
            json_body=json_body,
            headers=headers,
            compress=compress,
        )

    def _iter_cursor_pages(
        self,
        fetcher,
        *,
        page_size: int = 200,
        cursor: str | None = None,
        **kwargs: Any,
    ) -> Iterator[dict[str, Any]]:
        next_cursor = cursor
        while True:
            page = fetcher(limit=page_size, cursor=next_cursor, **kwargs)
            items = page.get("items") or []
            for item in items:
                yield item
            if not page.get("has_more"):
                break
            next_cursor = page.get("next_cursor")
            if not next_cursor:
                break

    # ------------------------------------------------------------------
    # Identity & master data (8 routes)
    # ------------------------------------------------------------------

    def me(self) -> dict[str, Any]:
        """``GET /api/v1/me`` — inspect current API client identity, scopes, and quotas."""
        return self.request("GET", "/api/v1/me").data

    def list_sites(
        self,
        *,
        limit: int = 50,
        cursor: str | None = None,
        external_id: str | None = None,
        updated_after: str | None = None,
        filter: str | None = None,
        fields: str | None = None,
    ) -> dict[str, Any]:
        """``GET /api/v1/sites`` — list authorized sites using cursor pagination."""
        params = {
            "limit": limit,
            "cursor": cursor,
            "external_id": external_id,
            "updated_after": updated_after,
            "filter": filter,
            "fields": fields,
        }
        return self.request("GET", "/api/v1/sites", params=params).data

    def iter_sites(
        self,
        *,
        page_size: int = 200,
        external_id: str | None = None,
        updated_after: str | None = None,
        filter: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Iterate across all pages of ``GET /api/v1/sites``."""
        return self._iter_cursor_pages(
            self.list_sites,
            page_size=page_size,
            external_id=external_id,
            updated_after=updated_after,
            filter=filter,
        )

    def list_racks(
        self,
        *,
        limit: int = 50,
        cursor: str | None = None,
        site_id: str | None = None,
        external_id: str | None = None,
        updated_after: str | None = None,
        filter: str | None = None,
        fields: str | None = None,
    ) -> dict[str, Any]:
        """``GET /api/v1/racks`` — list authorized racks using cursor pagination."""
        params = {
            "limit": limit,
            "cursor": cursor,
            "site_id": site_id,
            "external_id": external_id,
            "updated_after": updated_after,
            "filter": filter,
            "fields": fields,
        }
        return self.request("GET", "/api/v1/racks", params=params).data

    def iter_racks(
        self,
        *,
        page_size: int = 200,
        site_id: str | None = None,
        external_id: str | None = None,
        updated_after: str | None = None,
        filter: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Iterate across all pages of ``GET /api/v1/racks``."""
        return self._iter_cursor_pages(
            self.list_racks,
            page_size=page_size,
            site_id=site_id,
            external_id=external_id,
            updated_after=updated_after,
            filter=filter,
        )

    def list_tags(
        self,
        *,
        limit: int = 50,
        cursor: str | None = None,
        category: str | None = None,
        filter: str | None = None,
        fields: str | None = None,
    ) -> dict[str, Any]:
        """``GET /api/v1/tags`` — list tag definitions using cursor pagination."""
        params = {"limit": limit, "cursor": cursor, "category": category, "filter": filter, "fields": fields}
        return self.request("GET", "/api/v1/tags", params=params).data

    def iter_tags(
        self,
        *,
        page_size: int = 200,
        category: str | None = None,
        filter: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Iterate across all pages of ``GET /api/v1/tags``."""
        return self._iter_cursor_pages(
            self.list_tags,
            page_size=page_size,
            category=category,
            filter=filter,
        )

    def list_vendors(self) -> dict[str, Any]:
        """``GET /api/v1/vendors`` — return standard vendor dictionary."""
        return self.request("GET", "/api/v1/vendors").data

    def list_platforms(self) -> dict[str, Any]:
        """``GET /api/v1/platforms`` — return standard platform and driver dictionary."""
        return self.request("GET", "/api/v1/platforms").data

    def list_asset_types(self) -> dict[str, Any]:
        """``GET /api/v1/asset-types`` — return standard asset type dictionary."""
        return self.request("GET", "/api/v1/asset-types").data

    def list_credentials(
        self,
        *,
        limit: int = 50,
        cursor: str | None = None,
        protocol: str | None = None,
        filter: str | None = None,
        fields: str | None = None,
    ) -> dict[str, Any]:
        """``GET /api/v1/credentials`` — list masked, zero-plaintext credential summaries."""
        params = {"limit": limit, "cursor": cursor, "protocol": protocol, "filter": filter, "fields": fields}
        return self.request("GET", "/api/v1/credentials", params=params).data

    def iter_credentials(
        self,
        *,
        page_size: int = 200,
        protocol: str | None = None,
        filter: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Iterate across all pages of ``GET /api/v1/credentials``."""
        return self._iter_cursor_pages(
            self.list_credentials,
            page_size=page_size,
            protocol=protocol,
            filter=filter,
        )

    # ------------------------------------------------------------------
    # Physical assets read / write (5 routes)
    # ------------------------------------------------------------------

    def list_assets(
        self,
        *,
        limit: int = 50,
        cursor: str | None = None,
        external_id: str | None = None,
        updated_after: str | None = None,
        site_id: str | None = None,
        asset_type: str | None = None,
        filter: str | None = None,
        fields: str | None = None,
    ) -> dict[str, Any]:
        """``GET /api/v1/assets`` — list physical assets with optional incremental/filter/fields queries."""
        params = {
            "limit": limit,
            "cursor": cursor,
            "external_id": external_id,
            "updated_after": updated_after,
            "site_id": site_id,
            "asset_type": asset_type,
            "filter": filter,
            "fields": fields,
        }
        return self.request("GET", "/api/v1/assets", params=params).data

    def iter_assets(
        self,
        *,
        page_size: int = 200,
        external_id: str | None = None,
        updated_after: str | None = None,
        site_id: str | None = None,
        asset_type: str | None = None,
        filter: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Iterate across all pages of ``GET /api/v1/assets``."""
        return self._iter_cursor_pages(
            self.list_assets,
            page_size=page_size,
            external_id=external_id,
            updated_after=updated_after,
            site_id=site_id,
            asset_type=asset_type,
            filter=filter,
        )

    def get_asset(self, asset_id: str, *, fields: str | None = None) -> dict[str, Any]:
        """``GET /api/v1/assets/{asset_id}`` — return asset details."""
        return self.request("GET", f"/api/v1/assets/{asset_id}", params={"fields": fields}).data

    def get_asset_with_etag(self, asset_id: str) -> tuple[dict[str, Any], str]:
        """``GET /api/v1/assets/{asset_id}`` — return ``(asset_dict, strong_etag)``."""
        resp = self.request("GET", f"/api/v1/assets/{asset_id}")
        etag = resp.etag or ""
        return resp.data, etag

    def create_asset(
        self,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
        compress: bool = False,
    ) -> dict[str, Any]:
        """``POST /api/v1/assets`` — create a single asset with idempotency protection."""
        key = _ensure_idempotency_key(idempotency_key)
        return self.request(
            "POST",
            "/api/v1/assets",
            json_body=dict(payload),
            headers={"Idempotency-Key": key},
            compress=compress,
        ).data

    def upsert_asset(
        self,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
        compress: bool = False,
    ) -> dict[str, Any]:
        """``POST /api/v1/assets/upsert`` — create or update a single asset by ``external_id``."""
        key = _ensure_idempotency_key(idempotency_key)
        return self.request(
            "POST",
            "/api/v1/assets/upsert",
            json_body=dict(payload),
            headers={"Idempotency-Key": key},
            compress=compress,
        ).data

    def patch_asset(
        self,
        asset_id: str,
        patch_body: Mapping[str, Any],
        *,
        if_match: str,
        auto_create_tags: bool = False,
    ) -> dict[str, Any]:
        """``PATCH /api/v1/assets/{asset_id}`` — RFC 7396 Merge Patch with strong ``If-Match``."""
        etag = (if_match or "").strip()
        if not etag:
            raise ValueError("if_match (strong ETag) is required for patch_asset.")
        params = {"auto_create_tags": auto_create_tags} if auto_create_tags else None
        return self.request(
            "PATCH",
            f"/api/v1/assets/{asset_id}",
            params=params,
            json_body=dict(patch_body),
            headers={"If-Match": etag},
        ).data

    def delete_asset(self, asset_id: str, *, hard: bool = False) -> dict[str, Any]:
        """``DELETE /api/v1/assets/{asset_id}`` — soft-decommission (default) or hard-delete an asset."""
        params = {"hard": "true"} if hard else None
        return self.request("DELETE", f"/api/v1/assets/{asset_id}", params=params).data

    def delete_site(self, site_id: str) -> dict[str, Any]:
        """``DELETE /api/v1/sites/{site_id}`` — delete an empty authorized site."""
        return self.request("DELETE", f"/api/v1/sites/{site_id}").data

    def delete_rack(self, rack_id: str) -> dict[str, Any]:
        """``DELETE /api/v1/racks/{rack_id}`` — delete an empty authorized rack."""
        return self.request("DELETE", f"/api/v1/racks/{rack_id}").data

    def delete_tag(self, tag_id: str) -> dict[str, Any]:
        """``DELETE /api/v1/tags/{tag_id}`` — delete a tag definition."""
        return self.request("DELETE", f"/api/v1/tags/{tag_id}").data

    # ------------------------------------------------------------------
    # Async batch sync & import jobs (7 routes)
    # ------------------------------------------------------------------

    def _batch_upsert(
        self,
        path: str,
        payload: Mapping[str, Any],
        *,
        idempotency_key: str | None = None,
        compress: bool = False,
    ) -> dict[str, Any]:
        key = _ensure_idempotency_key(idempotency_key)
        return self.request(
            "POST",
            path,
            json_body=dict(payload),
            headers={"Idempotency-Key": key},
            compress=compress,
        ).data

    def batch_upsert_sites(
        self,
        items: list[dict[str, Any]],
        *,
        dry_run: bool = False,
        on_conflict: str = "update",
        idempotency_key: str | None = None,
        compress: bool = False,
    ) -> dict[str, Any]:
        """``POST /api/v1/sites/batch-upsert`` — enqueue async site batch job (1..200 items)."""
        payload = {"dry_run": dry_run, "on_conflict": on_conflict, "items": items}
        return self._batch_upsert(
            "/api/v1/sites/batch-upsert",
            payload,
            idempotency_key=idempotency_key,
            compress=compress,
        )

    def batch_upsert_racks(
        self,
        items: list[dict[str, Any]],
        *,
        dry_run: bool = False,
        on_conflict: str = "update",
        idempotency_key: str | None = None,
        compress: bool = False,
    ) -> dict[str, Any]:
        """``POST /api/v1/racks/batch-upsert`` — enqueue async rack batch job (1..200 items)."""
        payload = {"dry_run": dry_run, "on_conflict": on_conflict, "items": items}
        return self._batch_upsert(
            "/api/v1/racks/batch-upsert",
            payload,
            idempotency_key=idempotency_key,
            compress=compress,
        )

    def batch_upsert_tags(
        self,
        items: list[dict[str, Any]],
        *,
        dry_run: bool = False,
        on_conflict: str = "update",
        idempotency_key: str | None = None,
        compress: bool = False,
    ) -> dict[str, Any]:
        """``POST /api/v1/tags/batch-upsert`` — enqueue async tag batch job (1..200 items)."""
        payload = {"dry_run": dry_run, "on_conflict": on_conflict, "items": items}
        return self._batch_upsert(
            "/api/v1/tags/batch-upsert",
            payload,
            idempotency_key=idempotency_key,
            compress=compress,
        )

    def batch_upsert_assets(
        self,
        items: list[dict[str, Any]],
        *,
        dry_run: bool = False,
        on_conflict: str = "update",
        enrollment_mode: str = "inventory_only",
        auto_create_tags: bool = False,
        idempotency_key: str | None = None,
        compress: bool = False,
    ) -> dict[str, Any]:
        """``POST /api/v1/assets/batch-upsert`` — enqueue async asset batch/enrollment job (1..200 items)."""
        payload = {
            "dry_run": dry_run,
            "on_conflict": on_conflict,
            "enrollment_mode": enrollment_mode,
            "auto_create_tags": auto_create_tags,
            "items": items,
        }
        return self._batch_upsert(
            "/api/v1/assets/batch-upsert",
            payload,
            idempotency_key=idempotency_key,
            compress=compress,
        )

    def get_import_job(self, batch_id: str) -> dict[str, Any]:
        """``GET /api/v1/import-jobs/{batch_id}`` — query async import job status and summary."""
        return self.request("GET", f"/api/v1/import-jobs/{batch_id}").data

    def list_import_job_items(
        self,
        batch_id: str,
        *,
        limit: int = 50,
        cursor: str | None = None,
        action: str | None = None,
        stage: str | None = None,
    ) -> dict[str, Any]:
        """``GET /api/v1/import-jobs/{batch_id}/items`` — query per-row import job items."""
        params = {
            "limit": limit,
            "cursor": cursor,
            "action": action,
            "stage": stage,
        }
        return self.request("GET", f"/api/v1/import-jobs/{batch_id}/items", params=params).data

    def iter_import_job_items(
        self,
        batch_id: str,
        *,
        page_size: int = 200,
        action: str | None = None,
        stage: str | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Iterate across all pages of ``GET /api/v1/import-jobs/{batch_id}/items``."""
        next_cursor: str | None = None
        while True:
            page = self.list_import_job_items(
                batch_id,
                limit=page_size,
                cursor=next_cursor,
                action=action,
                stage=stage,
            )
            for item in page.get("items") or []:
                yield item
            if not page.get("has_more"):
                break
            next_cursor = page.get("next_cursor")
            if not next_cursor:
                break

    def retry_import_job(self, batch_id: str) -> dict[str, Any]:
        """``POST /api/v1/import-jobs/{batch_id}/retry`` — retry retryable failed items/stages in place."""
        return self.request("POST", f"/api/v1/import-jobs/{batch_id}/retry").data

    def wait_import_job(
        self,
        batch_id: str,
        *,
        poll_interval: float = 2.0,
        timeout: float = 300.0,
    ) -> dict[str, Any]:
        """Poll ``get_import_job(batch_id)`` until a terminal status is reached or timeout expires."""
        deadline = time.monotonic() + float(timeout)
        interval = max(0.05, float(poll_interval))
        while True:
            job = self.get_import_job(batch_id)
            if job.get("status") in _TERMINAL_JOB_STATUSES:
                return job
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise NexoraAPIError(
                    f"Timed out waiting for import job {batch_id!r} (last status={job.get('status')!r}).",
                    status_code=0,
                    code="TIMEOUT",
                )
            time.sleep(min(interval, remaining))

    def __repr__(self) -> str:
        return f"NexoraOpenClient(base_url={self.base_url!r}, api_key='nxk_***REDACTED***')"
