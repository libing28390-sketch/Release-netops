"""P0a read-only routes for Nexora Open Platform v1."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .auth import (
    OpenAPIClientContext,
    OpenAPIError,
    authenticate_api_key_request,
    require_scope,
    resolve_allowed_site_ids,
)
from .repository import (
    ASSET_FILTER_FIELDS,
    CREDENTIAL_FILTER_FIELDS,
    RACK_FILTER_FIELDS,
    SITE_FILTER_FIELDS,
    TAG_FILTER_FIELDS,
    parse_filter_terms,
)
from .schemas import (
    AssetDetail,
    AssetSummary,
    AssetTypeSummary,
    CredentialSummary,
    CursorPage,
    MeResponse,
    PlatformSummary,
    RackSummary,
    SiteSummary,
    TagSummary,
    VendorSummary,
    compute_strong_etag,
    decode_cursor,
    encode_cursor,
    project_asset_detail,
    project_asset_summary,
    project_credential_summary,
)

router = APIRouter()

_TAG_MASTER = ["身份与基础主数据"]
_TAG_ASSETS = ["物理资产读写"]


def _validate_filter_or_400(filter_expr: str | None, allowed_fields: dict[str, tuple[str, bool]]) -> str | None:
    if not filter_expr or not filter_expr.strip():
        return None
    try:
        parse_filter_terms(filter_expr, allowed_fields)
    except ValueError as exc:
        raise OpenAPIError(
            400,
            "BAD_REQUEST",
            str(exc),
            details=[{"field": "filter", "code": "INVALID_FILTER", "message": str(exc)}],
        ) from exc
    return filter_expr.strip()


_ASSET_LIST_CORE_FIELDS = (
    "id", "public_id", "hostname", "management_ip", "asset_type",
    "vendor", "model", "site_id", "site_name", "rack",
    "status", "lifecycle_status", "external_id",
)
_SITE_CORE_FIELDS = ("id", "site_code", "site_name", "city", "address", "status")
_RACK_CORE_FIELDS = ("id", "site_id", "rack_code", "rack_name", "room", "total_u", "used_u", "available_u", "status")
_TAG_CORE_FIELDS = ("id", "category", "code", "label", "label_zh")
_CREDENTIAL_CORE_FIELDS = ("id", "name", "protocol", "account_role", "created_at")


def _compact_record(
    model: BaseModel,
    fields: list[str] | None = None,
    default_core_fields: tuple[str, ...] | None = None,
) -> dict[str, object]:
    """Return exact requested ``fields``, or concise core non-empty fields by default."""
    raw = model.model_dump()
    if fields is not None:
        return {k: raw[k] for k in fields if k in raw}
    keys = default_core_fields if default_core_fields is not None else tuple(raw.keys())
    return {
        k: raw[k]
        for k in keys
        if k in raw and raw[k] is not None and raw[k] != "" and raw[k] != []
    }


def _parse_fields_or_400(fields_expr: str | None, model_cls: type[BaseModel]) -> list[str] | None:
    if not fields_expr or not fields_expr.strip():
        return None
    allowed = set(model_cls.model_fields.keys())
    requested: list[str] = []
    for part in fields_expr.split(","):
        name = part.strip()
        if not name:
            continue
        if name not in allowed:
            raise OpenAPIError(
                400,
                "BAD_REQUEST",
                f"Unsupported field '{name}'. Allowed fields: {', '.join(sorted(allowed))}",
                details=[{"field": "fields", "code": "INVALID_FIELD", "message": f"Unknown field '{name}'"}],
            )
        if name not in requested:
            requested.append(name)
    return requested or None


def _parse_cursor_or_400(cursor: str | None) -> tuple[str, str] | None:
    if not cursor:
        return None
    try:
        return decode_cursor(cursor)
    except ValueError as exc:
        raise OpenAPIError(
            400,
            "INVALID_CURSOR",
            "Malformed pagination cursor.",
            details=[{"field": "cursor", "code": "INVALID_CURSOR", "message": str(exc)}],
        ) from exc


@router.get(
    "/me",
    response_model=MeResponse,
    tags=_TAG_MASTER,
    summary="查询当前 API 客户端身份",
    description="返回当前 API Key 对应的客户端身份、租户、来源编码、已授予 Scope、站点白名单与配额配置。\n\n**鉴权**：仅需有效机器 API Key（`nxk_live_*`），无需额外 Scope。",
)
def get_me(
    client: OpenAPIClientContext = Depends(authenticate_api_key_request),
) -> MeResponse:
    return MeResponse(
        client_id=client.id,
        public_id=client.public_id,
        name=client.name,
        tenant_id=client.tenant_id,
        source_code=client.source_code,
        scopes=sorted(client.scopes),
        allowed_site_ids=sorted(client.allowed_site_ids),
        writable_fields=sorted(client.writable_fields),
        rate_limit_rpm=client.rate_limit_rpm,
        max_active_jobs=client.max_active_jobs,
        expires_at=client.expires_at,
    )


@router.get(
    "/assets",
    response_model=CursorPage[AssetSummary],
    tags=_TAG_ASSETS,
    summary="查询资产列表",
    description="游标分页查询物理资产列表，默认自动省略空值字段；支持 `filter` 过滤及 `fields` 按需返回指定字段。\n\n**所需 Scope**：`assets:read`。",
)
def list_assets(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, description="分页偏移量（从第几条开始返回，默认 0，与 cursor 二选一）"),
    cursor: str | None = Query(default=None),
    external_id: str | None = Query(default=None, max_length=256),
    updated_after: str | None = Query(default=None, max_length=64),
    site_id: str | None = Query(default=None, max_length=128),
    asset_type: str | None = Query(default=None, max_length=64),
    filter: str | None = Query(default=None, max_length=256, description="关键字或逗号分隔 field:value 过滤（如 vendor:huawei,status:active）"),
    fields: str | None = Query(default=None, max_length=512, description="按逗号指定返回字段（如 hostname,management_ip,vendor,model,status）"),
    client: OpenAPIClientContext = require_scope("assets:read"),
) -> JSONResponse:
    decoded_cursor = _parse_cursor_or_400(cursor)
    clean_filter = _validate_filter_or_400(filter, ASSET_FILTER_FIELDS)
    selected_fields = _parse_fields_or_400(fields, AssetSummary)
    repo = request.app.state.open_api_repo
    resolved_site = (
        repo.resolve_site_id(tenant_id=client.tenant_id, site_ref=site_id)
        if site_id and hasattr(repo, "resolve_site_id")
        else site_id
    )
    allowed_sites = resolve_allowed_site_ids(client, resolved_site)
    list_kwargs = {
        "tenant_id": client.tenant_id,
        "source_code": client.source_code,
        "allowed_site_ids": allowed_sites,
        "external_id": external_id,
        "updated_after": updated_after,
        "asset_type": asset_type,
        "cursor": decoded_cursor,
        "limit": limit,
    }
    if clean_filter is not None:
        list_kwargs["filter_expr"] = clean_filter
    if offset > 0:
        list_kwargs["offset"] = offset
    rows, has_more = repo.list_assets(**list_kwargs)
    items = [project_asset_summary(row) for row in rows]
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = encode_cursor(last.updated_at, last.public_id)
    return JSONResponse(
        content={
            "items": [_compact_record(item, selected_fields, _ASSET_LIST_CORE_FIELDS) for item in items],
            "has_more": has_more,
            "next_cursor": next_cursor,
        }
    )


@router.get(
    "/assets/{asset_id}",
    response_model=AssetDetail,
    tags=_TAG_ASSETS,
    summary="查询单个资产详情",
    description="按资产 ID 或 `public_id` 返回资产详情（默认省略空值字段，支持 `fields` 按需裁剪），响应头返回强 `ETag`。\n\n**所需 Scope**：`assets:read`。",
)
def get_asset_detail(
    asset_id: str,
    request: Request,
    response: Response,
    fields: str | None = Query(default=None, max_length=512, description="按逗号指定返回字段"),
    client: OpenAPIClientContext = require_scope("assets:read"),
) -> JSONResponse:
    selected_fields = _parse_fields_or_400(fields, AssetDetail)
    allowed_sites = resolve_allowed_site_ids(client, None)
    repo = request.app.state.open_api_repo
    row = repo.get_asset(
        tenant_id=client.tenant_id,
        source_code=client.source_code,
        asset_id=asset_id,
        allowed_site_ids=allowed_sites,
    )
    if not row:
        raise OpenAPIError(404, "ASSET_NOT_FOUND", "Asset not found or outside authorized scope.")
    detail = project_asset_detail(row)
    etag = compute_strong_etag(detail.public_id, detail.version, detail.updated_at)
    return JSONResponse(
        content=_compact_record(detail, selected_fields),
        headers={"ETag": etag},
    )


@router.get(
    "/sites",
    response_model=CursorPage[SiteSummary],
    tags=_TAG_MASTER,
    summary="查询授权站点列表",
    description="游标分页查询授权站点列表，默认省略空值字段；支持 `filter` 与 `fields`。\n\n**所需 Scope**：`master_data:read`。",
)
def list_sites(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, description="分页偏移量（从第几条开始返回，默认 0，与 cursor 二选一）"),
    cursor: str | None = Query(default=None),
    external_id: str | None = Query(default=None, max_length=256),
    updated_after: str | None = Query(default=None, max_length=64),
    filter: str | None = Query(default=None, max_length=256, description="关键字或 field:value 过滤（支持 site_code/site_name/city/status）"),
    fields: str | None = Query(default=None, max_length=512, description="按逗号指定返回字段（如 id,site_code,site_name,city）"),
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> JSONResponse:
    decoded_cursor = _parse_cursor_or_400(cursor)
    clean_filter = _validate_filter_or_400(filter, SITE_FILTER_FIELDS)
    selected_fields = _parse_fields_or_400(fields, SiteSummary)
    allowed_sites = resolve_allowed_site_ids(client, None)
    repo = request.app.state.open_api_repo
    list_kwargs = {
        "tenant_id": client.tenant_id,
        "source_code": client.source_code,
        "allowed_site_ids": allowed_sites,
        "external_id": external_id,
        "updated_after": updated_after,
        "cursor": decoded_cursor,
        "limit": limit,
    }
    if clean_filter is not None:
        list_kwargs["filter_expr"] = clean_filter
    if offset > 0:
        list_kwargs["offset"] = offset
    rows, has_more = repo.list_sites(**list_kwargs)
    items = [
        SiteSummary(
            id=str(r.get("id") or ""),
            public_id=str(r.get("public_id") or r.get("id") or ""),
            version=int(r.get("version") or 1),
            site_code=str(r.get("site_code") or ""),
            site_name=str(r.get("site_name") or ""),
            country=str(r.get("country") or ""),
            state_province=str(r.get("state_province") or ""),
            city=str(r.get("city") or ""),
            district=str(r.get("district") or ""),
            timezone=str(r.get("timezone") or "Asia/Shanghai"),
            address=str(r.get("address") or ""),
            status=str(r.get("status") or "active"),
            external_id=str(r["external_id"]) if r.get("external_id") is not None else None,
            created_at=str(r.get("created_at") or ""),
            updated_at=str(r.get("updated_at") or ""),
        )
        for r in rows
    ]
    next_cursor = encode_cursor(items[-1].updated_at, items[-1].public_id) if (has_more and items) else None
    return JSONResponse(
        content={
            "items": [_compact_record(item, selected_fields, _SITE_CORE_FIELDS) for item in items],
            "has_more": has_more,
            "next_cursor": next_cursor,
        }
    )


@router.get(
    "/racks",
    response_model=CursorPage[RackSummary],
    tags=_TAG_MASTER,
    summary="查询授权机柜列表",
    description="游标分页查询授权机柜列表，默认省略空值字段；支持 `site_id`、`filter` 与 `fields`。\n\n**所需 Scope**：`master_data:read`。",
)
def list_racks(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, description="分页偏移量（从第几条开始返回，默认 0，与 cursor 二选一）"),
    cursor: str | None = Query(default=None),
    site_id: str | None = Query(default=None, max_length=128),
    external_id: str | None = Query(default=None, max_length=256),
    updated_after: str | None = Query(default=None, max_length=64),
    filter: str | None = Query(default=None, max_length=256, description="关键字或 field:value 过滤（支持 rack_code/rack_name/floor/room/status）"),
    fields: str | None = Query(default=None, max_length=512, description="按逗号指定返回字段（如 id,site_id,rack_code,rack_name,total_u）"),
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> JSONResponse:
    decoded_cursor = _parse_cursor_or_400(cursor)
    clean_filter = _validate_filter_or_400(filter, RACK_FILTER_FIELDS)
    selected_fields = _parse_fields_or_400(fields, RackSummary)
    repo = request.app.state.open_api_repo
    resolved_site = (
        repo.resolve_site_id(tenant_id=client.tenant_id, site_ref=site_id)
        if site_id and hasattr(repo, "resolve_site_id")
        else site_id
    )
    allowed_sites = resolve_allowed_site_ids(client, resolved_site)
    list_kwargs = {
        "tenant_id": client.tenant_id,
        "source_code": client.source_code,
        "allowed_site_ids": allowed_sites,
        "external_id": external_id,
        "updated_after": updated_after,
        "cursor": decoded_cursor,
        "limit": limit,
    }
    if clean_filter is not None:
        list_kwargs["filter_expr"] = clean_filter
    if offset > 0:
        list_kwargs["offset"] = offset
    rows, has_more = repo.list_racks(**list_kwargs)
    items = [
        RackSummary(
            id=str(r.get("id") or ""),
            public_id=str(r.get("public_id") or r.get("id") or ""),
            version=int(r.get("version") or 1),
            site_id=str(r.get("site_id") or ""),
            rack_code=str(r.get("rack_code") or ""),
            rack_name=str(r.get("rack_name") or ""),
            floor=str(r.get("floor") or ""),
            room=str(r.get("room") or ""),
            row=str(r.get("row") or ""),
            total_u=int(r.get("total_u") or 42),
            used_u=int(r.get("used_u") or 0),
            available_u=int(r.get("available_u") or 42),
            status=str(r.get("status") or "active"),
            description=str(r.get("description") or ""),
            external_id=str(r["external_id"]) if r.get("external_id") is not None else None,
            created_at=str(r.get("created_at") or ""),
            updated_at=str(r.get("updated_at") or ""),
        )
        for r in rows
    ]
    next_cursor = encode_cursor(items[-1].updated_at, items[-1].public_id) if (has_more and items) else None
    return JSONResponse(
        content={
            "items": [_compact_record(item, selected_fields, _RACK_CORE_FIELDS) for item in items],
            "has_more": has_more,
            "next_cursor": next_cursor,
        }
    )


@router.get(
    "/tags",
    response_model=CursorPage[TagSummary],
    tags=_TAG_MASTER,
    summary="查询标签定义列表",
    description="游标分页查询标签定义，默认省略空值字段；支持 `category`、`filter` 与 `fields`。\n\n**所需 Scope**：`master_data:read`。",
)
def list_tags(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, description="分页偏移量（从第几条开始返回，默认 0，与 cursor 二选一）"),
    cursor: str | None = Query(default=None),
    category: str | None = Query(default=None, max_length=64),
    filter: str | None = Query(default=None, max_length=256, description="关键字或 field:value 过滤（支持 category/code/label/label_zh）"),
    fields: str | None = Query(default=None, max_length=512, description="按逗号指定返回字段（如 code,label,label_zh,category）"),
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> JSONResponse:
    decoded_cursor = _parse_cursor_or_400(cursor)
    clean_filter = _validate_filter_or_400(filter, TAG_FILTER_FIELDS)
    selected_fields = _parse_fields_or_400(fields, TagSummary)
    repo = request.app.state.open_api_repo
    list_kwargs = {"category": category, "cursor": decoded_cursor, "limit": limit}
    if clean_filter is not None:
        list_kwargs["filter_expr"] = clean_filter
    if offset > 0:
        list_kwargs["offset"] = offset
    rows, has_more = repo.list_tags(**list_kwargs)
    items = [
        TagSummary(
            id=str(r.get("id") or ""),
            category=str(r.get("category") or ""),
            code=str(r.get("code") or ""),
            label=str(r.get("label") or ""),
            label_zh=str(r.get("label_zh") or ""),
            color=str(r.get("color") or ""),
            description=str(r.get("description") or ""),
            source_type=str(r.get("source_type") or "manual"),
            is_active=bool(r.get("is_active", True)),
            created_at=str(r.get("created_at") or ""),
            updated_at=str(r.get("updated_at") or ""),
        )
        for r in rows
    ]
    next_cursor = encode_cursor(items[-1].updated_at, items[-1].id) if (has_more and items) else None
    return JSONResponse(
        content={
            "items": [_compact_record(item, selected_fields, _TAG_CORE_FIELDS) for item in items],
            "has_more": has_more,
            "next_cursor": next_cursor,
        }
    )


@router.get(
    "/vendors",
    response_model=dict[str, list[VendorSummary]],
    tags=_TAG_MASTER,
    summary="查询标准厂商字典",
    description="获取标准厂商字典，支持 `filter` 按编码或名称关键字过滤。\n\n**所需 Scope**：`master_data:read`。",
)
def list_vendors(
    request: Request,
    filter: str | None = Query(default=None, max_length=128, description="关键字过滤（按 code 或 name 模糊匹配）"),
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> dict[str, list[VendorSummary]]:
    repo = request.app.state.open_api_repo
    items = [VendorSummary(**item) for item in repo.list_vendors()]
    if filter and filter.strip():
        kw = filter.strip().lower()
        items = [x for x in items if kw in x.code.lower() or kw in x.name.lower()]
    return {"items": items}


@router.get(
    "/platforms",
    response_model=dict[str, list[PlatformSummary]],
    tags=_TAG_MASTER,
    summary="查询标准平台字典",
    description="获取当前租户可见的标准设备平台与连接驱动字典，支持 `filter` 关键字过滤。\n\n**所需 Scope**：`master_data:read`。",
)
def list_platforms(
    request: Request,
    filter: str | None = Query(default=None, max_length=128, description="关键字过滤（按编码、名称、厂商或驱动匹配）"),
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> dict[str, list[PlatformSummary]]:
    repo = request.app.state.open_api_repo
    rows = repo.list_platforms(tenant_id=client.tenant_id)
    items = [
        PlatformSummary(
            platform_code=str(r.get("platform_code") or ""),
            name_en=str(r.get("name_en") or ""),
            name_zh=str(r.get("name_zh") or ""),
            vendor=str(r.get("vendor") or ""),
            connection_driver=str(r.get("connection_driver") or ""),
            status=str(r.get("status") or "ACTIVE"),
        )
        for r in rows
    ]
    if filter and filter.strip():
        kw = filter.strip().lower()
        items = [
            x for x in items
            if kw in x.platform_code.lower() or kw in x.name_en.lower() or kw in x.name_zh.lower()
            or kw in x.vendor.lower() or kw in x.connection_driver.lower()
        ]
    return {"items": items}


@router.get(
    "/asset-types",
    response_model=dict[str, list[AssetTypeSummary]],
    tags=_TAG_MASTER,
    summary="查询标准资产类型字典",
    description="获取系统支持的资产类型标准字典，支持 `filter` 关键字过滤。\n\n**所需 Scope**：`master_data:read`。",
)
def list_asset_types(
    request: Request,
    filter: str | None = Query(default=None, max_length=128, description="关键字过滤（按 code、name 或 description 匹配）"),
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> dict[str, list[AssetTypeSummary]]:
    repo = request.app.state.open_api_repo
    items = [AssetTypeSummary(**item) for item in repo.list_asset_types()]
    if filter and filter.strip():
        kw = filter.strip().lower()
        items = [x for x in items if kw in x.code.lower() or kw in x.name.lower() or kw in x.description.lower()]
    return {"items": items}


@router.get(
    "/credentials",
    response_model=CursorPage[CredentialSummary],
    tags=_TAG_MASTER,
    summary="查询可绑定凭据摘要",
    description="游标分页查询可绑定凭据摘要（默认省略空值，严格脱敏永不返回明文密码）；支持 `protocol`、`filter` 与 `fields`。\n\n**所需 Scope**：`credentials:read`。",
)
def list_credentials(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, description="分页偏移量（从第几条开始返回，默认 0，与 cursor 二选一）"),
    cursor: str | None = Query(default=None),
    protocol: str | None = Query(default=None, max_length=64),
    filter: str | None = Query(default=None, max_length=256, description="关键字或 field:value 过滤（支持 name/protocol/account_role）"),
    fields: str | None = Query(default=None, max_length=512, description="按逗号指定返回字段（如 id,name,protocol）"),
    client: OpenAPIClientContext = require_scope("credentials:read"),
) -> JSONResponse:
    decoded_cursor = _parse_cursor_or_400(cursor)
    clean_filter = _validate_filter_or_400(filter, CREDENTIAL_FILTER_FIELDS)
    selected_fields = _parse_fields_or_400(fields, CredentialSummary)
    repo = request.app.state.open_api_repo
    list_kwargs = {"protocol": protocol, "cursor": decoded_cursor, "limit": limit}
    if clean_filter is not None:
        list_kwargs["filter_expr"] = clean_filter
    if offset > 0:
        list_kwargs["offset"] = offset
    rows, has_more = repo.list_credentials(**list_kwargs)
    items = [project_credential_summary(row) for row in rows]
    next_cursor = encode_cursor(items[-1].created_at, items[-1].id) if (has_more and items) else None
    return JSONResponse(
        content={
            "items": [_compact_record(item, selected_fields, _CREDENTIAL_CORE_FIELDS) for item in items],
            "has_more": has_more,
            "next_cursor": next_cursor,
        }
    )
