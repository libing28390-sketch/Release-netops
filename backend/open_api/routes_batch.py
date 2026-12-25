"""P0b async batch sync & import-job routes for Nexora Open Platform v1 (PR-05 / PR-06 / PR-07)."""
from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, Header, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from services.open_api_batch_service import (
    MAX_BATCH_ITEMS,
    enqueue_batch_job,
    get_import_job,
    list_import_job_items,
    retry_import_job,
)

from .auth import OpenAPIClientContext, OpenAPIError, authenticate_api_key_request, require_scope
from .schemas import decode_cursor, encode_cursor

router = APIRouter(tags=["Open API v1 Batch"])


class BatchUpsertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    dry_run: bool = False
    on_conflict: Literal["update", "skip"] = "update"
    items: list[dict[str, Any]] = Field(..., min_length=1, max_length=MAX_BATCH_ITEMS)


class AssetBatchUpsertRequest(BatchUpsertRequest):
    enrollment_mode: Literal["inventory_only", "identify", "monitor"] = "inventory_only"
    auto_create_tags: bool = False


class BatchJobAcceptedResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str
    attempt: int
    status: str
    dry_run: bool
    status_url: str
    created_at: str


class ImportJobSummaryCounts(BaseModel):
    model_config = ConfigDict(extra="forbid")

    total: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    skipped: int = 0
    conflicts: int = 0
    invalid: int = 0
    failed: int = 0


class ImportJobDetailResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str
    attempt: int
    resource_type: str
    dry_run: bool
    status: str
    created_at: str | None = None
    started_at: str | None = None
    finished_at: str | None = None
    summary: ImportJobSummaryCounts
    items_url: str


class ImportJobItemResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    row: int
    row_index: int
    external_id: str = ""
    action: str | None = None
    resource_public_id: str | None = None
    asset_id: str | None = None
    field: str | None = None
    code: str | None = None
    message: str | None = None
    changes: dict[str, Any] = Field(default_factory=dict)
    stage_inventory: str
    stage_identify: str
    stage_monitor: str
    retryable: bool = False


class ImportJobItemsPageResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    batch_id: str
    attempt: int
    dry_run: bool
    items: list[ImportJobItemResponse]
    has_more: bool
    next_cursor: str | None = None


def _require_tag_write_scope(
    client: OpenAPIClientContext = Depends(authenticate_api_key_request),
) -> OpenAPIClientContext:
    if "master_data:write" not in client.scopes and "tags:create" not in client.scopes:
        raise OpenAPIError(
            403,
            "INSUFFICIENT_SCOPE",
            "API client lacks required scope ('master_data:write' or 'tags:create').",
            details=[
                {
                    "field": "scopes",
                    "code": "MISSING_SCOPE",
                    "message": "Requires 'master_data:write' or 'tags:create'.",
                }
            ],
        )
    return client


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


def _accepted_json_response(status_code: int, body: dict[str, Any], headers: dict[str, str]) -> JSONResponse:
    return JSONResponse(status_code=status_code, content=body, headers=headers)


@router.post(
    "/sites/batch-upsert",
    status_code=202,
    response_model=BatchJobAcceptedResponse,
    summary="Batch dry-run or upsert sites asynchronously",
)
def batch_upsert_sites(
    payload: BatchUpsertRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    client: OpenAPIClientContext = require_scope("master_data:write"),
) -> JSONResponse:
    status_code, body, headers = enqueue_batch_job(
        client=client,
        resource_type="site",
        operation="POST:/api/v1/sites/batch-upsert",
        idempotency_key=idempotency_key or "",
        items=payload.items,
        dry_run=payload.dry_run,
        on_conflict=payload.on_conflict,
    )
    return _accepted_json_response(status_code, body, headers)


@router.post(
    "/racks/batch-upsert",
    status_code=202,
    response_model=BatchJobAcceptedResponse,
    summary="Batch dry-run or upsert racks asynchronously",
)
def batch_upsert_racks(
    payload: BatchUpsertRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    client: OpenAPIClientContext = require_scope("master_data:write"),
) -> JSONResponse:
    status_code, body, headers = enqueue_batch_job(
        client=client,
        resource_type="rack",
        operation="POST:/api/v1/racks/batch-upsert",
        idempotency_key=idempotency_key or "",
        items=payload.items,
        dry_run=payload.dry_run,
        on_conflict=payload.on_conflict,
    )
    return _accepted_json_response(status_code, body, headers)


@router.post(
    "/tags/batch-upsert",
    status_code=202,
    response_model=BatchJobAcceptedResponse,
    summary="Batch dry-run or upsert tag definitions asynchronously",
)
def batch_upsert_tags(
    payload: BatchUpsertRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    client: OpenAPIClientContext = Depends(_require_tag_write_scope),
) -> JSONResponse:
    status_code, body, headers = enqueue_batch_job(
        client=client,
        resource_type="tag",
        operation="POST:/api/v1/tags/batch-upsert",
        idempotency_key=idempotency_key or "",
        items=payload.items,
        dry_run=payload.dry_run,
        on_conflict=payload.on_conflict,
    )
    return _accepted_json_response(status_code, body, headers)


@router.post(
    "/assets/batch-upsert",
    status_code=202,
    response_model=BatchJobAcceptedResponse,
    summary="Batch dry-run or upsert physical assets asynchronously",
)
def batch_upsert_assets(
    payload: AssetBatchUpsertRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
    client: OpenAPIClientContext = require_scope("assets:write"),
) -> JSONResponse:
    status_code, body, headers = enqueue_batch_job(
        client=client,
        resource_type="asset",
        operation="POST:/api/v1/assets/batch-upsert",
        idempotency_key=idempotency_key or "",
        items=payload.items,
        dry_run=payload.dry_run,
        on_conflict=payload.on_conflict,
        enrollment_mode=payload.enrollment_mode,
        auto_create_tags=payload.auto_create_tags,
    )
    return _accepted_json_response(status_code, body, headers)


@router.get(
    "/import-jobs/{batch_id}",
    response_model=ImportJobDetailResponse,
    summary="Get async import job status, summary counts, and items URL",
)
def get_import_job_detail(
    batch_id: str,
    client: OpenAPIClientContext = require_scope("import_jobs:read"),
) -> ImportJobDetailResponse:
    data = get_import_job(client=client, batch_id=batch_id)
    return ImportJobDetailResponse(
        batch_id=data["batch_id"],
        attempt=data["attempt"],
        resource_type=data["resource_type"],
        dry_run=data["dry_run"],
        status=data["status"],
        created_at=data["created_at"],
        started_at=data["started_at"],
        finished_at=data["finished_at"],
        summary=ImportJobSummaryCounts(**data["summary"]),
        items_url=data["items_url"],
    )


@router.get(
    "/import-jobs/{batch_id}/items",
    response_model=ImportJobItemsPageResponse,
    summary="List cursor-paginated per-row import job results",
)
def get_import_job_items(
    batch_id: str,
    limit: int = Query(default=50, ge=1, le=200),
    cursor: str | None = Query(default=None),
    action: str | None = Query(default=None, max_length=32),
    stage: str | None = Query(default=None, max_length=32),
    client: OpenAPIClientContext = require_scope("import_jobs:read"),
) -> ImportJobItemsPageResponse:
    decoded_cursor = _parse_cursor_or_400(cursor)
    job, rows, has_more = list_import_job_items(
        client=client,
        batch_id=batch_id,
        action=action,
        stage=stage,
        cursor=decoded_cursor,
        limit=limit,
    )
    is_asset = job["resource_type"] == "asset"
    items: list[ImportJobItemResponse] = []
    for r in rows:
        payload = r.get("payload_json") or {}
        raw_row_num = payload.get("row")
        row_num = int(raw_row_num) if isinstance(raw_row_num, int) else (int(r["row_index"]) + 1)
        pub_id = r.get("resource_public_id")
        items.append(
            ImportJobItemResponse(
                row=row_num,
                row_index=int(r["row_index"]),
                external_id=str(r.get("external_id") or ""),
                action=r.get("action"),
                resource_public_id=pub_id,
                asset_id=pub_id if is_asset else None,
                field=r.get("field"),
                code=r.get("code"),
                message=r.get("message"),
                changes=r.get("changes_json") or {},
                stage_inventory=str(r["stage_inventory"]),
                stage_identify=str(r["stage_identify"]),
                stage_monitor=str(r["stage_monitor"]),
                retryable=bool(r.get("retryable", False)),
            )
        )
    next_cursor = None
    if has_more and rows:
        last = rows[-1]
        next_cursor = encode_cursor(str(last["row_index"]), str(last["id"]))
    return ImportJobItemsPageResponse(
        batch_id=job["batch_id"],
        attempt=int(job["attempt"]),
        dry_run=bool(job["dry_run"]),
        items=items,
        has_more=has_more,
        next_cursor=next_cursor,
    )


@router.post(
    "/import-jobs/{batch_id}/retry",
    status_code=202,
    response_model=BatchJobAcceptedResponse,
    summary="Retry only retryable failed items or stages in place (increments attempt)",
)
def retry_import_job_route(
    batch_id: str,
    request: Request,
    client: OpenAPIClientContext = require_scope("import_jobs:write"),
) -> JSONResponse:
    request_id = str(getattr(request.state, "request_id", "") or "")
    status_code, body, headers = retry_import_job(
        client=client,
        batch_id=batch_id,
        request_id=request_id,
    )
    return _accepted_json_response(status_code, body, headers)


__all__ = ["router"]
