"""P0a single-asset write routes for Nexora Open Platform v1 (PR-04).

Exposes:
- ``POST /assets``: single create (``Idempotency-Key`` required, 201 + ``Location`` + ``ETag``)
- ``POST /assets/upsert``: external-mapping upsert (``Idempotency-Key`` required, 201/200 + ``ETag``)
- ``PATCH /assets/{asset_id}``: RFC 7396 JSON Merge Patch (``If-Match`` required, 200 + new ``ETag``)

Entry order on POST routes:
``auth -> rate_limit -> scope -> schema -> Idempotency-Key check -> write``.
"""
from __future__ import annotations

import hashlib
import json
from typing import Any

from fastapi import APIRouter, Body, Header, Query, Request
from fastapi.responses import JSONResponse

from repository.open_api_repository import OpenApiRepository
from services.open_api_asset_write_service import (
    create_single_asset,
    patch_single_asset,
    upsert_single_asset,
)

from .auth import OpenAPIClientContext, OpenAPIError, require_scope
from .schemas import (
    AssetCreateRequest,
    AssetUpsertRequest,
    AssetWriteResponse,
    compute_strong_etag,
)

router = APIRouter(tags=["Open API v1"])

_CONTROL_FIELDS = frozenset({"external_id", "on_conflict", "source_updated_at", "auto_create_tags"})


def _validate_idempotency_key(raw_key: str | None) -> str:
    key = (raw_key or "").strip()
    if not key:
        raise OpenAPIError(
            400,
            "MISSING_IDEMPOTENCY_KEY",
            "Idempotency-Key header is required for write POST requests.",
            details=[{"field": "Idempotency-Key", "code": "MISSING_IDEMPOTENCY_KEY", "message": "Header is required."}],
        )
    if len(key) > 128 or any(ord(ch) < 0x21 or ord(ch) > 0x7E for ch in key):
        raise OpenAPIError(
            400,
            "INVALID_IDEMPOTENCY_KEY",
            "Idempotency-Key must be 1..128 printable ASCII characters without whitespace.",
            details=[{"field": "Idempotency-Key", "code": "INVALID_IDEMPOTENCY_KEY", "message": "Invalid Idempotency-Key format."}],
        )
    return key


def _compute_request_hash(operation: str, payload: dict[str, Any]) -> str:
    canonical = json.dumps({"op": operation, "body": payload}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _build_replay_response(record: dict[str, Any]) -> JSONResponse:
    status_code = int(record.get("response_status") or 200)
    body = record.get("response_body_json") or {}
    headers: dict[str, str] = {"X-Idempotency-Replayed": "true"}
    if isinstance(body, dict) and isinstance(body.get("asset"), dict):
        asset = body["asset"]
        pub_id = str(asset.get("public_id") or asset.get("id") or "")
        version = int(asset.get("version") or 1)
        updated_at = str(asset.get("updated_at") or "")
        if pub_id:
            headers["ETag"] = compute_strong_etag(pub_id, version, updated_at)
            if status_code == 201:
                headers["Location"] = f"/api/v1/assets/{pub_id}"
    return JSONResponse(status_code=status_code, content=body, headers=headers)


def _execute_idempotent_post(
    *,
    client: OpenAPIClientContext,
    operation: str,
    idempotency_key: str,
    request_payload: dict[str, Any],
    executor,
) -> JSONResponse:
    oa_repo = OpenApiRepository()
    req_hash = _compute_request_hash(operation, request_payload)
    outcome, existing = oa_repo.acquire_idempotency_key(
        client_id=client.id,
        operation=operation,
        idempotency_key=idempotency_key,
        request_hash=req_hash,
    )
    if outcome == "replay":
        return _build_replay_response(existing)
    if outcome == "payload_mismatch":
        raise OpenAPIError(
            409,
            "IDEMPOTENCY_KEY_REUSED",
            "Idempotency-Key was already used with a different request payload.",
            details=[{"field": "Idempotency-Key", "code": "IDEMPOTENCY_KEY_REUSED", "message": "Request payload differs from original key usage."}],
        )
    if outcome == "in_flight":
        raise OpenAPIError(
            409,
            "IDEMPOTENCY_CONFLICT",
            "A request with this Idempotency-Key is currently being processed.",
            details=[{"field": "Idempotency-Key", "code": "IDEMPOTENCY_CONFLICT", "message": "Concurrent request with same Idempotency-Key is in flight."}],
        )

    try:
        result = executor()
        response_model = AssetWriteResponse(
            action=result.action,
            asset=result.asset,
            changes=result.changes,
        )
        content = response_model.model_dump()
        oa_repo.complete_idempotency_key(
            client_id=client.id,
            operation=operation,
            idempotency_key=idempotency_key,
            response_status=result.http_status,
            response_body_json=content,
        )
        headers: dict[str, str] = {"ETag": result.etag}
        if result.http_status == 201:
            headers["Location"] = f"/api/v1/assets/{result.asset['public_id']}"
        return JSONResponse(status_code=result.http_status, content=content, headers=headers)
    except Exception:
        try:
            oa_repo.release_idempotency_key(
                client_id=client.id,
                operation=operation,
                idempotency_key=idempotency_key,
            )
        except Exception:
            pass
        raise


@router.post(
    "/assets",
    response_model=AssetWriteResponse,
    status_code=201,
    summary="Create a single asset (Idempotency-Key required)",
)
def create_asset_route(
    request: Request,
    body: AssetCreateRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    client: OpenAPIClientContext = require_scope("assets:write"),
) -> JSONResponse:
    clean_key = _validate_idempotency_key(idempotency_key)
    raw_dump = body.model_dump(exclude_unset=True)
    asset_fields = {k: v for k, v in raw_dump.items() if k not in _CONTROL_FIELDS}

    return _execute_idempotent_post(
        client=client,
        operation="POST:/assets",
        idempotency_key=clean_key,
        request_payload=raw_dump,
        executor=lambda: create_single_asset(
            client,
            asset_fields,
            external_id=body.external_id,
            source_updated_at=body.source_updated_at,
            auto_create_tags=body.auto_create_tags,
        ),
    )


@router.post(
    "/assets/upsert",
    response_model=AssetWriteResponse,
    summary="Upsert a single asset by external_id (Idempotency-Key required)",
)
def upsert_asset_route(
    request: Request,
    body: AssetUpsertRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    client: OpenAPIClientContext = require_scope("assets:write"),
) -> JSONResponse:
    clean_key = _validate_idempotency_key(idempotency_key)
    raw_dump = body.model_dump(exclude_unset=True)
    asset_fields = {k: v for k, v in raw_dump.items() if k not in _CONTROL_FIELDS}

    return _execute_idempotent_post(
        client=client,
        operation="POST:/assets/upsert",
        idempotency_key=clean_key,
        request_payload=raw_dump,
        executor=lambda: upsert_single_asset(
            client,
            asset_fields,
            external_id=body.external_id,
            on_conflict=body.on_conflict,
            source_updated_at=body.source_updated_at,
            auto_create_tags=body.auto_create_tags,
        ),
    )


@router.patch(
    "/assets/{asset_id}",
    response_model=AssetWriteResponse,
    summary="Partially update an asset using RFC 7396 JSON Merge Patch (If-Match required)",
)
def patch_asset_route(
    asset_id: str,
    request: Request,
    patch_body: dict[str, Any] = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    auto_create_tags: bool = Query(default=False),
    client: OpenAPIClientContext = require_scope("assets:write"),
) -> JSONResponse:
    result = patch_single_asset(
        client,
        asset_id=asset_id,
        patch_body=patch_body,
        if_match=if_match,
        auto_create_tags=auto_create_tags,
    )
    response_model = AssetWriteResponse(
        action=result.action,
        asset=result.asset,
        changes=result.changes,
    )
    return JSONResponse(
        status_code=200,
        content=response_model.model_dump(),
        headers={"ETag": result.etag},
    )


__all__ = ["router"]
