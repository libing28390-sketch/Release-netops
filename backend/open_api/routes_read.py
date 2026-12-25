"""P0a read-only routes for Nexora Open Platform v1."""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query, Request, Response

from .auth import (
    OpenAPIClientContext,
    OpenAPIError,
    authenticate_api_key_request,
    require_scope,
    resolve_allowed_site_ids,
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

router = APIRouter(tags=["Open API v1"])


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


@router.get("/me", response_model=MeResponse, summary="Current API client identity and permissions")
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


@router.get("/assets", response_model=CursorPage[AssetSummary], summary="List assets with cursor pagination")
def list_assets(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    external_id: str | None = Query(default=None, max_length=256),
    updated_after: str | None = Query(default=None, max_length=64),
    site_id: str | None = Query(default=None, max_length=128),
    asset_type: str | None = Query(default=None, max_length=64),
    client: OpenAPIClientContext = require_scope("assets:read"),
) -> CursorPage[AssetSummary]:
    decoded_cursor = _parse_cursor_or_400(cursor)
    allowed_sites = resolve_allowed_site_ids(client, site_id)
    repo = request.app.state.open_api_repo
    rows, has_more = repo.list_assets(
        tenant_id=client.tenant_id,
        source_code=client.source_code,
        allowed_site_ids=allowed_sites,
        external_id=external_id,
        updated_after=updated_after,
        asset_type=asset_type,
        cursor=decoded_cursor,
        limit=limit,
    )
    items = [project_asset_summary(row) for row in rows]
    next_cursor = None
    if has_more and items:
        last = items[-1]
        next_cursor = encode_cursor(last.updated_at, last.public_id)
    return CursorPage[AssetSummary](items=items, has_more=has_more, next_cursor=next_cursor)


@router.get("/assets/{asset_id}", response_model=AssetDetail, summary="Get single asset detail with strong ETag")
def get_asset_detail(
    asset_id: str,
    request: Request,
    response: Response,
    client: OpenAPIClientContext = require_scope("assets:read"),
) -> AssetDetail:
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
    response.headers["ETag"] = compute_strong_etag(detail.public_id, detail.version, detail.updated_at)
    return detail


@router.get("/sites", response_model=CursorPage[SiteSummary], summary="List authorized sites with cursor pagination")
def list_sites(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    external_id: str | None = Query(default=None, max_length=256),
    updated_after: str | None = Query(default=None, max_length=64),
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> CursorPage[SiteSummary]:
    decoded_cursor = _parse_cursor_or_400(cursor)
    allowed_sites = resolve_allowed_site_ids(client, None)
    repo = request.app.state.open_api_repo
    rows, has_more = repo.list_sites(
        tenant_id=client.tenant_id,
        source_code=client.source_code,
        allowed_site_ids=allowed_sites,
        external_id=external_id,
        updated_after=updated_after,
        cursor=decoded_cursor,
        limit=limit,
    )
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
    return CursorPage[SiteSummary](items=items, has_more=has_more, next_cursor=next_cursor)


@router.get("/racks", response_model=CursorPage[RackSummary], summary="List authorized racks with cursor pagination")
def list_racks(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    site_id: str | None = Query(default=None, max_length=128),
    external_id: str | None = Query(default=None, max_length=256),
    updated_after: str | None = Query(default=None, max_length=64),
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> CursorPage[RackSummary]:
    decoded_cursor = _parse_cursor_or_400(cursor)
    allowed_sites = resolve_allowed_site_ids(client, site_id)
    repo = request.app.state.open_api_repo
    rows, has_more = repo.list_racks(
        tenant_id=client.tenant_id,
        source_code=client.source_code,
        allowed_site_ids=allowed_sites,
        external_id=external_id,
        updated_after=updated_after,
        cursor=decoded_cursor,
        limit=limit,
    )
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
    return CursorPage[RackSummary](items=items, has_more=has_more, next_cursor=next_cursor)


@router.get("/tags", response_model=CursorPage[TagSummary], summary="List tag definitions with cursor pagination")
def list_tags(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    category: str | None = Query(default=None, max_length=64),
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> CursorPage[TagSummary]:
    decoded_cursor = _parse_cursor_or_400(cursor)
    repo = request.app.state.open_api_repo
    rows, has_more = repo.list_tags(category=category, cursor=decoded_cursor, limit=limit)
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
    return CursorPage[TagSummary](items=items, has_more=has_more, next_cursor=next_cursor)


@router.get("/vendors", response_model=dict[str, list[VendorSummary]], summary="List standard vendor dictionary")
def list_vendors(
    request: Request,
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> dict[str, list[VendorSummary]]:
    repo = request.app.state.open_api_repo
    return {"items": [VendorSummary(**item) for item in repo.list_vendors()]}


@router.get("/platforms", response_model=dict[str, list[PlatformSummary]], summary="List standard platform dictionary")
def list_platforms(
    request: Request,
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> dict[str, list[PlatformSummary]]:
    repo = request.app.state.open_api_repo
    rows = repo.list_platforms(tenant_id=client.tenant_id)
    return {
        "items": [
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
    }


@router.get("/asset-types", response_model=dict[str, list[AssetTypeSummary]], summary="List standard asset type dictionary")
def list_asset_types(
    request: Request,
    client: OpenAPIClientContext = require_scope("master_data:read"),
) -> dict[str, list[AssetTypeSummary]]:
    repo = request.app.state.open_api_repo
    return {"items": [AssetTypeSummary(**item) for item in repo.list_asset_types()]}


@router.get(
    "/credentials",
    response_model=CursorPage[CredentialSummary],
    summary="List bindable credential summaries (secret-free)",
)
def list_credentials(
    request: Request,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    protocol: str | None = Query(default=None, max_length=64),
    client: OpenAPIClientContext = require_scope("credentials:read"),
) -> CursorPage[CredentialSummary]:
    decoded_cursor = _parse_cursor_or_400(cursor)
    repo = request.app.state.open_api_repo
    rows, has_more = repo.list_credentials(protocol=protocol, cursor=decoded_cursor, limit=limit)
    items = [project_credential_summary(row) for row in rows]
    next_cursor = encode_cursor(items[-1].created_at, items[-1].id) if (has_more and items) else None
    return CursorPage[CredentialSummary](items=items, has_more=has_more, next_cursor=next_cursor)
