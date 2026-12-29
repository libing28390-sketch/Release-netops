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

router = APIRouter(tags=["异步批量同步与导入作业"])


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
    summary="站点异步批量写入",
    description="异步提交站点批量干跑（`dry_run=true`）或写入作业，单次 `1..200` 条，受理返回 `202 Accepted` 与 `batch_id`。\n\n**所需 Scope**：`master_data:write`。\n**特殊请求头**：必传 `Idempotency-Key`。",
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
    summary="机柜异步批量写入",
    description="异步提交机柜批量干跑或写入作业（单次 `1..200` 条），自动校验所属站点授权与 `total_u` 范围及缩容冲突。\n\n**所需 Scope**：`master_data:write`。\n**特殊请求头**：必传 `Idempotency-Key`。",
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
    summary="标签异步批量写入",
    description="异步提交标签定义批量干跑或写入作业（单次 `1..200` 条，行内 `external_id` 可选）。\n\n**所需 Scope**：`master_data:write` **或** `tags:create`。\n**特殊请求头**：必传 `Idempotency-Key`。",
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
    summary="物理资产异步批量写入与纳管",
    description="异步提交物理资产批量干跑、入库、设备识别与监控纳管作业（单次 `1..200` 条），按三阶段流水线执行。\n\n**所需 Scope**：`assets:write`（按模式附加 `tags:create` / `credentials:bind` / `identify:trigger` / `monitor:enroll`）。\n**特殊请求头**：必传 `Idempotency-Key`。",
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
    summary="查询导入作业状态与汇总",
    description="查询指定异步导入作业的执行状态、起止时间、各结果分类统计汇总及明细列表入口（作业保留 7 天）。\n\n**所需 Scope**：`import_jobs:read`。",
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
    summary="查询导入作业逐行明细",
    description="游标分页查询导入作业逐行处理结果、变更字段、三阶段状态及错误码，支持按 `action` 与 `stage` 过滤。\n\n**所需 Scope**：`import_jobs:read`。",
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
    summary="原地重试导入作业失败项",
    description="仅将 `retryable=true` 的失败项或失败阶段重置为 `pending` 并重新入队，原地递增 `attempt` 计数（无需 `Idempotency-Key`）。\n\n**所需 Scope**：`import_jobs:write`。",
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
