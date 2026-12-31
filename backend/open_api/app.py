"""Isolated FastAPI sub-application factory for Nexora Open Platform v1."""
from __future__ import annotations

import logging
from typing import Any
import zlib

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from core.api_security import RuntimeIntegrityError, ensure_protected_runtime_integrity
from core.context import request_id_var, resolve_request_id
from core.license import enforce_license_for_request

from .auth import ClientRateLimiter, OpenAPIError, extract_client_ip
from .repository import DatabaseOpenAPIRepository, OpenAPIRepositoryProtocol
from .routes_read import router as read_router
from .routes_write import router as write_router
from .routes_batch import router as batch_router
from .schemas import ErrorDetailItem, ErrorEnvelope, redact_string

logger = logging.getLogger(__name__)

MAX_REQUEST_BODY_BYTES = 2 * 1024 * 1024  # 2 MiB decompressed & raw cap
_OPEN_API_DOC_PATHS = frozenset({"/docs", "/docs/oauth2-redirect", "/redoc", "/openapi.json"})


def _get_request_id(request: Request) -> str:
    rid = getattr(request.state, "request_id", None)
    if rid:
        return str(rid)
    header_rid = request.headers.get("x-request-id")
    if header_rid:
        return resolve_request_id(header_rid, prefix="req")
    ctx_rid = request_id_var.get("-")
    if ctx_rid and ctx_rid != "-":
        return resolve_request_id(ctx_rid, prefix="req")
    return resolve_request_id(None, prefix="req")


def runtime_unavailable_response(request_id: str) -> JSONResponse:
    return _error_response(
        status_code=503, code="RUNTIME_INTEGRITY_FAILED",
        message="Protected runtime integrity verification failed.",
        request_id=request_id, headers={"Cache-Control": "no-store"},
    )


def _error_response(
    *,
    status_code: int,
    code: str,
    message: str,
    request_id: str,
    details: list[dict[str, Any]] | None = None,
    headers: dict[str, str] | None = None,
) -> JSONResponse:
    envelope = ErrorEnvelope(
        code=code,
        message=redact_string(message),
        request_id=request_id,
        details=[ErrorDetailItem(**d) for d in (details or [])],
    )
    resp_headers = {"X-Request-Id": request_id}
    if headers:
        resp_headers.update(headers)
    return JSONResponse(
        status_code=status_code,
        content=envelope.model_dump(),
        headers=resp_headers,
    )


class GzipAndBodyCapMiddleware:
    """ASGI middleware enforcing 2 MiB body cap and bounded streaming gzip decompression."""

    def __init__(self, app: ASGIApp, max_bytes: int = MAX_REQUEST_BODY_BYTES) -> None:
        self.app = app
        self.max_bytes = max(1, int(max_bytes))

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        headers = {k.lower(): v for k, v in (scope.get("headers") or ())}
        raw_req_id = headers.get(b"x-request-id", b"").decode("latin1", errors="ignore")
        request_id = resolve_request_id(raw_req_id or None, prefix="req")
        content_encoding = headers.get(b"content-encoding", b"").decode("latin1", errors="ignore").strip().lower()
        content_length_raw = headers.get(b"content-length", b"").decode("latin1", errors="ignore").strip()

        if content_encoding not in ("", "identity", "gzip"):
            resp = _error_response(
                status_code=415,
                code="UNSUPPORTED_CONTENT_ENCODING",
                message="Unsupported Content-Encoding; only identity and gzip are supported.",
                request_id=request_id,
            )
            await resp(scope, receive, send)
            return

        if content_encoding != "gzip" and content_length_raw:
            try:
                if int(content_length_raw) > self.max_bytes:
                    resp = _error_response(
                        status_code=413,
                        code="REQUEST_BODY_TOO_LARGE",
                        message=f"Request body exceeds maximum size of {self.max_bytes} bytes.",
                        request_id=request_id,
                    )
                    await resp(scope, receive, send)
                    return
            except ValueError:
                pass

        method = str(scope.get("method") or "GET").upper()
        if method in ("GET", "HEAD", "OPTIONS") and content_encoding != "gzip":
            await self.app(scope, receive, send)
            return

        chunks: list[bytes] = []
        total_raw = 0
        more_body = True
        while more_body:
            message: Message = await receive()
            if message["type"] == "http.disconnect":
                return
            chunk = message.get("body", b"")
            if chunk:
                total_raw += len(chunk)
                if total_raw > self.max_bytes:
                    resp = _error_response(
                        status_code=413,
                        code="REQUEST_BODY_TOO_LARGE",
                        message=f"Request body exceeds maximum size of {self.max_bytes} bytes.",
                        request_id=request_id,
                    )
                    await resp(scope, receive, send)
                    return
                chunks.append(chunk)
            more_body = bool(message.get("more_body", False))

        raw_body = b"".join(chunks)
        final_body = raw_body
        new_scope = dict(scope)

        if content_encoding == "gzip" and raw_body:
            decompressor = zlib.decompressobj(16 + zlib.MAX_WBITS)
            out_parts: list[bytes] = []
            decompressed_total = 0
            try:
                # Decompress incrementally with a strict cap (+1 byte sentinel to detect overflow)
                pos = 0
                step = 65536
                while pos < len(raw_body):
                    piece = raw_body[pos : pos + step]
                    pos += step
                    remaining_budget = (self.max_bytes - decompressed_total) + 1
                    decoded = decompressor.decompress(piece, remaining_budget)
                    decompressed_total += len(decoded)
                    if decompressed_total > self.max_bytes or decompressor.unconsumed_tail:
                        resp = _error_response(
                            status_code=413,
                            code="REQUEST_BODY_TOO_LARGE",
                            message=f"Decompressed gzip body exceeds maximum size of {self.max_bytes} bytes.",
                            request_id=request_id,
                        )
                        await resp(scope, receive, send)
                        return
                    out_parts.append(decoded)
                tail = decompressor.flush(self.max_bytes - decompressed_total + 1)
                decompressed_total += len(tail)
                if decompressed_total > self.max_bytes or not decompressor.eof:
                    if decompressed_total > self.max_bytes:
                        resp = _error_response(
                            status_code=413,
                            code="REQUEST_BODY_TOO_LARGE",
                            message=f"Decompressed gzip body exceeds maximum size of {self.max_bytes} bytes.",
                            request_id=request_id,
                        )
                    else:
                        resp = _error_response(
                            status_code=400,
                            code="INVALID_GZIP_BODY",
                            message="Truncated or malformed gzip request body.",
                            request_id=request_id,
                        )
                    await resp(scope, receive, send)
                    return
                out_parts.append(tail)
                final_body = b"".join(out_parts)
            except zlib.error:
                resp = _error_response(
                    status_code=400,
                    code="INVALID_GZIP_BODY",
                    message="Malformed gzip request body.",
                    request_id=request_id,
                )
                await resp(scope, receive, send)
                return

            # Rewrite headers: strip Content-Encoding and update Content-Length
            filtered_headers = [
                (k, v)
                for k, v in (scope.get("headers") or ())
                if k.lower() not in (b"content-encoding", b"content-length")
            ]
            filtered_headers.append((b"content-length", str(len(final_body)).encode("ascii")))
            new_scope["headers"] = filtered_headers

        body_sent = False

        async def _replay_receive() -> Message:
            nonlocal body_sent
            if not body_sent:
                body_sent = True
                return {"type": "http.request", "body": final_body, "more_body": False}
            return {"type": "http.request", "body": b"", "more_body": False}

        await self.app(new_scope, _replay_receive, send)


_OPEN_API_DESCRIPTION = """面向系统集成、资产迁移、第三方监控（Zabbix / Prometheus）与自动化编排的机器对机器（M2M）开放接口（数据面 `/api/v1/*`，严格隔离管理面与 AI 内部路由）。

### 公共接入约定
- **鉴权方式**：`Authorization: Bearer nxk_live_<token>`（仅接受机器 API Key，显式拒绝用户 JWT）。
- **请求限额与压缩**：支持 `Content-Encoding: identity` 或 `gzip`；原始与解压后请求体均不得超过 **2 MiB**。
- **限流与配额**：分钟级滑动窗口限流（响应头 `X-RateLimit-Limit` / `X-RateLimit-Remaining` / `X-RateLimit-Reset`），默认 `120` RPM、并发活跃导入作业上限 `2`。
- **游标分页**：列表接口统一返回 `items` / `has_more` / `next_cursor`，`limit` 范围 `1..200`（默认 `50`）。
- **幂等与并发控制**：单条与批量写 `POST` 必传 `Idempotency-Key`（7 天有效）；`PATCH` 必传强 `If-Match`（来自 `GET` 返回的 `ETag`）。
- **零明文凭据红线**：所有响应、错误明细与审计日志永不返回密码、私钥、SNMP 团体字或 API Key 原文。

### 零依赖 Python SDK 快速上手
```bash
pip install -e sdk/python
```
```python
from nexora_sdk import NexoraOpenClient

client = NexoraOpenClient(base_url="https://<nexora-host>", api_key="nxk_live_example_token")
print(client.me())
for asset in client.iter_assets(updated_after="2026-12-01T00:00:00Z", page_size=200):
    print(asset["public_id"], asset["hostname"], asset["management_ip"])
```"""



def create_open_api_app(
    *,
    repo: OpenAPIRepositoryProtocol | None = None,
    rate_limiter: ClientRateLimiter | None = None,
    max_body_bytes: int = MAX_REQUEST_BODY_BYTES,
) -> FastAPI:
    """Create the isolated Nexora Open Platform v1 FastAPI sub-application."""
    sub_app = FastAPI(
        title="Nexora 开放平台 API v1",
        version="1.0.0",
        description=_OPEN_API_DESCRIPTION,
        docs_url="/docs",
        redoc_url="/redoc",
        openapi_url="/openapi.json",
    )

    sub_app.state.open_api_repo = repo if repo is not None else DatabaseOpenAPIRepository()
    sub_app.state.open_api_rate_limiter = rate_limiter if rate_limiter is not None else ClientRateLimiter()

    sub_app.add_middleware(GzipAndBodyCapMiddleware, max_bytes=max_body_bytes)

    @sub_app.middleware("http")
    async def open_api_envelope_and_audit_middleware(request: Request, call_next):
        request_id = _get_request_id(request)
        request.state.request_id = request_id
        token = request_id_var.set(request_id)
        try:
            try:
                await ensure_protected_runtime_integrity()
                raw_path = request.url.path or "/"
                if raw_path == "/api/v1" or raw_path.startswith("/api/v1/"):
                    full_path = raw_path
                else:
                    full_path = f"/api/v1{raw_path if raw_path.startswith('/') else '/' + raw_path}"
                enforce_license_for_request(request.method, full_path, app_name="open_api_v1")
            except StarletteHTTPException as exc:
                if isinstance(exc.detail, dict):
                    detail_code = str(
                        exc.detail.get("code")
                        or ("SERVICE_UNAVAILABLE" if exc.status_code == 503 else "FORBIDDEN")
                    )
                    detail_msg = str(exc.detail.get("message") or "License check failed.")
                else:
                    detail_code = "SERVICE_UNAVAILABLE" if exc.status_code == 503 else "FORBIDDEN"
                    detail_msg = str(exc.detail or "License check failed.")
                response = _error_response(
                    status_code=exc.status_code,
                    code=detail_code,
                    message=detail_msg,
                    request_id=request_id,
                    headers=dict(exc.headers) if exc.headers else None,
                )
                _record_audit_safe(request, response.status_code)
                return response
            except RuntimeIntegrityError:
                response = runtime_unavailable_response(request_id)
                _record_audit_safe(request, response.status_code)
                return response
            except RuntimeError:
                logger.error("Protected runtime integrity failure in Open API [%s]", request_id, exc_info=True)
                response = _error_response(
                    status_code=503,
                    code="RUNTIME_INTEGRITY_FAILED",
                    message="Protected runtime integrity verification failed.",
                    request_id=request_id,
                )
                _record_audit_safe(request, response.status_code)
                return response
            response = await call_next(request)
            response.headers["X-Request-Id"] = request_id
            rl = getattr(request.state, "open_api_rate_limit", None)
            if rl is not None:
                for k, v in rl.headers().items():
                    response.headers.setdefault(k, v)
            _record_audit_safe(request, response.status_code)
            return response
        finally:
            request_id_var.reset(token)

    @sub_app.exception_handler(OpenAPIError)
    async def handle_open_api_error(request: Request, exc: OpenAPIError):
        request_id = _get_request_id(request)
        headers = dict(exc.headers)
        rl = getattr(request.state, "open_api_rate_limit", None)
        if rl is not None:
            for k, v in rl.headers().items():
                headers.setdefault(k, v)
        return _error_response(
            status_code=exc.status_code,
            code=exc.code,
            message=exc.message,
            request_id=request_id,
            details=exc.details,
            headers=headers,
        )

    @sub_app.exception_handler(RequestValidationError)
    async def handle_validation_error(request: Request, exc: RequestValidationError):
        request_id = _get_request_id(request)
        details: list[dict[str, Any]] = []
        for err in exc.errors():
            loc = [str(part) for part in err.get("loc", ()) if part != "body"]
            field = ".".join(loc) if loc else None
            msg = str(err.get("msg") or "Validation failed")
            details.append({"field": field, "code": str(err.get("type") or "VALIDATION_ERROR").upper(), "message": msg})
        return _error_response(
            status_code=422,
            code="VALIDATION_ERROR",
            message="Request validation failed.",
            request_id=request_id,
            details=details,
        )

    @sub_app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(request: Request, exc: StarletteHTTPException):
        request_id = _get_request_id(request)
        code_map = {
            400: "BAD_REQUEST",
            401: "UNAUTHORIZED",
            403: "FORBIDDEN",
            404: "NOT_FOUND",
            405: "METHOD_NOT_ALLOWED",
            409: "CONFLICT",
            412: "PRECONDITION_FAILED",
            413: "REQUEST_BODY_TOO_LARGE",
            422: "VALIDATION_ERROR",
            429: "RATE_LIMIT_EXCEEDED",
        }
        code = code_map.get(exc.status_code, "HTTP_ERROR")
        message = str(exc.detail) if isinstance(exc.detail, str) else "Request failed."
        return _error_response(
            status_code=exc.status_code,
            code=code,
            message=message,
            request_id=request_id,
        )

    @sub_app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception):
        request_id = _get_request_id(request)
        logger.error("Unhandled Open API error [%s]: %s", request_id, type(exc).__name__, exc_info=True)
        return _error_response(
            status_code=500,
            code="INTERNAL_ERROR",
            message="Internal server error.",
            request_id=request_id,
        )


    sub_app.include_router(read_router)
    sub_app.include_router(write_router)
    sub_app.include_router(batch_router)

    def _custom_openapi() -> dict[str, Any]:
        if sub_app.openapi_schema:
            return sub_app.openapi_schema
        schema = get_openapi(
            title=sub_app.title,
            version=sub_app.version,
            description=sub_app.description,
            routes=sub_app.routes,
        )
        components = schema.setdefault("components", {})
        security_schemes = components.setdefault("securitySchemes", {})
        security_schemes["BearerAuth"] = {
            "type": "http",
            "scheme": "bearer",
            "bearerFormat": "API Key (nxk_live_*)",
            "description": "机器 API Key：nxk_live_<token>（显式拒绝用户登录 JWT，仅在后台创建或轮换时一次性明文展示）。",
        }
        schema["security"] = [{"BearerAuth": []}]
        sub_app.openapi_schema = schema
        return sub_app.openapi_schema

    sub_app.openapi = _custom_openapi
    return sub_app


def _record_audit_safe(request: Request, status_code: int) -> None:
    path = request.url.path
    if path in _OPEN_API_DOC_PATHS or path.endswith(("/docs", "/redoc", "/openapi.json")):
        return
    repo = getattr(request.app.state, "open_api_repo", None)
    if repo is None:
        return
    client = getattr(request.state, "open_api_client", None)
    request_id = _get_request_id(request)
    try:
        repo.record_audit_log(
            {
                "request_id": request_id,
                "client_id": client.id if client else None,
                "tenant_id": client.tenant_id if client else None,
                "source_code": client.source_code if client else None,
                "method": request.method,
                "path": path,
                "action": f"{request.method.lower()}:{path}",
                "target_type": None,
                "target_id": None,
                "status_code": status_code,
                "result": "success" if 200 <= status_code < 400 else "error",
                "diff_json": {},
                "ip_address": extract_client_ip(request),
            }
        )
    except Exception as exc:
        logger.warning("Open API audit log write skipped [%s]: %s", request_id, type(exc).__name__)
