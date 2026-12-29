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

router = APIRouter(tags=["物理资产读写"])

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
    summary="创建单个资产",
    description="创建新的物理资产记录（可选绑定 `external_id`）。若 `external_id` 已存在则返回 `409 ASSET_IDENTITY_CONFLICT`。\n\n**所需 Scope**：`assets:write`（绑定凭据需 `credentials:bind`，自动建标签需 `tags:create`）。\n**特殊请求头**：必传 `Idempotency-Key`（1–128 位无空白可见 ASCII）。",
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
    summary="按外部 ID 写入或更新单个资产",
    description="以 `external_id`（在客户端 `source_code` 命名空间内）为锚点执行创建或更新；支持 `on_conflict=\"skip\"`。\n\n**所需 Scope**：`assets:write`（受 `writable_fields` 与受保护字段白名单约束）。\n**特殊请求头**：必传 `Idempotency-Key`。",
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
    summary="部分更新单个资产",
    description="遵循 **RFC 7396 JSON Merge Patch** 局部更新指定资产；省略字段不变，仅对 Nullable 字段允许传 `null` 清空。\n\n**所需 Scope**：`assets:write`。\n**特殊请求头**：必传精确匹配的强 `If-Match`（来自 `GET` 返回的 `ETag`），不匹配返回 `412 VERSION_CONFLICT`。",
)
def patch_asset_route(
    asset_id: str,
    request: Request,
    patch_body: dict[str, Any] = Body(...),
    if_match: str | None = Header(default=None, alias="If-Match"),
    auto_create_tags: bool = Query(default=False),
    client: OpenAPIClientContext = require_scope("assets:write"),
) -> JSONResponse:
    from .auth import resolve_allowed_site_ids

    resolved_asset_id = asset_id
    repo = getattr(request.app.state, "open_api_repo", None)
    if repo is not None and hasattr(repo, "get_asset"):
        found = repo.get_asset(
            tenant_id=client.tenant_id,
            source_code=client.source_code,
            asset_id=asset_id,
            allowed_site_ids=resolve_allowed_site_ids(client, None),
        )
        if found and found.get("public_id"):
            resolved_asset_id = str(found["public_id"])

    result = patch_single_asset(
        client,
        asset_id=resolved_asset_id,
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


@router.delete(
    "/assets/{asset_id}",
    summary="删除单个资产",
    description="删除授权范围内的物理资产；默认软下线（`status=decommissioned`、`lifecycle_status=retired`），显式传 `hard=true` 时物理删除。\n\n**所需 Scope**：`assets:delete`。",
)
def delete_asset_route(
    asset_id: str,
    request: Request,
    hard: bool = Query(default=False, description="是否物理删除（默认 false 仅软下线）"),
    client: OpenAPIClientContext = require_scope("assets:delete"),
) -> JSONResponse:
    from .auth import resolve_allowed_site_ids

    allowed_sites = resolve_allowed_site_ids(client, None)
    repo = request.app.state.open_api_repo
    deleted = repo.delete_asset(
        tenant_id=client.tenant_id,
        asset_id=asset_id,
        allowed_site_ids=allowed_sites,
        hard=hard,
    )
    if not deleted:
        raise OpenAPIError(404, "ASSET_NOT_FOUND", "Asset not found or outside authorized scope.")
    return JSONResponse(status_code=200, content=deleted)


@router.delete(
    "/sites/{site_id}",
    tags=["身份与基础主数据"],
    summary="删除站点",
    description="删除授权范围内的空站点；若站点下仍有机柜或资产则返回 `409 SITE_IN_USE`。\n\n**所需 Scope**：`master_data:delete`。",
)
def delete_site_route(
    site_id: str,
    request: Request,
    client: OpenAPIClientContext = require_scope("master_data:delete"),
) -> JSONResponse:
    from .auth import resolve_allowed_site_ids

    allowed_sites = resolve_allowed_site_ids(client, None)
    repo = request.app.state.open_api_repo
    outcome, data = repo.delete_site(
        tenant_id=client.tenant_id,
        site_id=site_id,
        allowed_site_ids=allowed_sites,
    )
    if outcome == "not_found":
        raise OpenAPIError(404, "SITE_NOT_FOUND", "Site not found or outside authorized scope.")
    if outcome == "in_use":
        raise OpenAPIError(409, "SITE_IN_USE", "Site still contains racks or assets and cannot be deleted.")
    return JSONResponse(status_code=200, content=data)


@router.delete(
    "/racks/{rack_id}",
    tags=["身份与基础主数据"],
    summary="删除机柜",
    description="删除授权范围内的空机柜；若机柜下仍有资产则返回 `409 RACK_IN_USE`。\n\n**所需 Scope**：`master_data:delete`。",
)
def delete_rack_route(
    rack_id: str,
    request: Request,
    client: OpenAPIClientContext = require_scope("master_data:delete"),
) -> JSONResponse:
    from .auth import resolve_allowed_site_ids

    allowed_sites = resolve_allowed_site_ids(client, None)
    repo = request.app.state.open_api_repo
    outcome, data = repo.delete_rack(
        tenant_id=client.tenant_id,
        rack_id=rack_id,
        allowed_site_ids=allowed_sites,
    )
    if outcome == "not_found":
        raise OpenAPIError(404, "RACK_NOT_FOUND", "Rack not found or outside authorized scope.")
    if outcome == "in_use":
        raise OpenAPIError(409, "RACK_IN_USE", "Rack still contains assets and cannot be deleted.")
    return JSONResponse(status_code=200, content=data)


@router.delete(
    "/tags/{tag_id}",
    tags=["身份与基础主数据"],
    summary="删除标签",
    description="按标签 ID 或编码删除标签定义及其关联记录。\n\n**所需 Scope**：`master_data:delete`。",
)
def delete_tag_route(
    tag_id: str,
    request: Request,
    client: OpenAPIClientContext = require_scope("master_data:delete"),
) -> JSONResponse:
    repo = request.app.state.open_api_repo
    deleted = repo.delete_tag(tag_id=tag_id)
    if not deleted:
        raise OpenAPIError(404, "TAG_NOT_FOUND", "Tag not found.")
    return JSONResponse(status_code=200, content=deleted)


__all__ = ["router"]
