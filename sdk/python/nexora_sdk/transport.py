"""Zero-dependency stdlib HTTP transport for Nexora SDK."""
from __future__ import annotations

import gzip
import json
import mimetypes
import os
import random
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Any, BinaryIO, Iterator, Mapping

from .errors import NexoraAPIError, redact_sensitive

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})
_IDEMPOTENCY_RETRY_CODES = frozenset({"IDEMPOTENCY_CONFLICT", "IDEMPOTENCY_IN_FLIGHT"})
_DEFAULT_MAX_BACKOFF = 30.0
_DEFAULT_MIN_BACKOFF = 1.0


@dataclass(frozen=True)
class APIResponse:
    """Normalized HTTP response returned by ``transport.request``."""

    status_code: int
    headers: dict[str, str]
    data: Any
    raw_body: bytes = field(repr=False)
    request_id: str | None = None

    @property
    def etag(self) -> str | None:
        return self.get_header("ETag")

    @property
    def content(self) -> bytes:
        """Raw response body bytes (alias for ``raw_body``)."""
        return self.raw_body

    @property
    def body(self) -> bytes:
        """Raw response body bytes (alias for ``raw_body``)."""
        return self.raw_body

    def json(self) -> Any:
        """Return parsed JSON payload (same as ``data``)."""
        return self.data

    def get_header(self, name: str, default: str | None = None) -> str | None:
        target = name.lower()
        for key, value in self.headers.items():
            if key.lower() == target:
                return value
        return default


def _normalize_headers(raw_headers: Mapping[str, str] | list[tuple[str, str]] | None) -> dict[str, str]:
    if not raw_headers:
        return {}
    pairs = raw_headers.items() if isinstance(raw_headers, Mapping) else raw_headers
    return {str(k): str(v) for k, v in pairs}


def _get_header_ci(headers: Mapping[str, str], name: str) -> str | None:
    target = name.lower()
    for key, value in headers.items():
        if key.lower() == target:
            return value
    return None


def _parse_retry_after(value: str | None) -> float | None:
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None
    try:
        seconds = float(text)
    except ValueError:
        return None
    return max(0.0, seconds)


def _encode_query(params: Mapping[str, Any] | None) -> str:
    if not params:
        return ""
    pairs: list[tuple[str, str]] = []
    for key, value in params.items():
        if value is None:
            continue
        if isinstance(value, bool):
            pairs.append((str(key), "true" if value else "false"))
        elif isinstance(value, (list, tuple)):
            for item in value:
                if item is None:
                    continue
                if isinstance(item, bool):
                    pairs.append((str(key), "true" if item else "false"))
                else:
                    pairs.append((str(key), str(item)))
        else:
            pairs.append((str(key), str(value)))
    if not pairs:
        return ""
    return urllib.parse.urlencode(pairs)


def _decode_response_body(raw_body: bytes, content_type: str | None) -> Any:
    if not raw_body:
        return None
    ct = (content_type or "").lower()
    if "application/json" in ct or ct.endswith("+json"):
        text = raw_body.decode("utf-8", errors="replace")
        if not text.strip():
            return None
        return json.loads(text)
    if ct.startswith("text/"):
        return raw_body.decode("utf-8", errors="replace")
    # Attempt JSON decode for unlabeled JSON payloads
    stripped = raw_body.lstrip()
    if stripped.startswith((b"{", b"[")):
        try:
            return json.loads(raw_body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
    return raw_body


def _build_error(
    status_code: int,
    headers: dict[str, str],
    raw_body: bytes,
    fallback_request_id: str | None = None,
) -> NexoraAPIError:
    content_type = _get_header_ci(headers, "Content-Type")
    request_id = _get_header_ci(headers, "X-Request-Id") or fallback_request_id
    retry_after = _parse_retry_after(_get_header_ci(headers, "Retry-After"))
    code = "HTTP_ERROR"
    message = f"HTTP {status_code}"
    details: list[Any] = []

    parsed: Any = None
    if raw_body:
        try:
            parsed = _decode_response_body(raw_body, content_type)
        except (UnicodeDecodeError, json.JSONDecodeError):
            parsed = None

    if isinstance(parsed, dict):
        if isinstance(parsed.get("code"), str):
            code = parsed["code"]
        if isinstance(parsed.get("message"), str) and parsed["message"]:
            message = parsed["message"]
        elif "detail" in parsed:
            detail_val = parsed["detail"]
            if isinstance(detail_val, str) and detail_val:
                message = detail_val
            elif isinstance(detail_val, list):
                details = detail_val
                message = "Request validation failed."
                if code == "HTTP_ERROR":
                    code = "VALIDATION_ERROR"
            elif isinstance(detail_val, dict):
                message = str(detail_val.get("message") or detail_val)
                details = [detail_val]
        if isinstance(parsed.get("request_id"), str) and parsed["request_id"]:
            request_id = parsed["request_id"]
        if isinstance(parsed.get("details"), list):
            details = parsed["details"]
    elif isinstance(parsed, str) and parsed.strip():
        message = parsed.strip()[:500]
    elif raw_body:
        message = raw_body.decode("utf-8", errors="replace").strip()[:500]

    return NexoraAPIError(
        message,
        status_code=status_code,
        code=code,
        request_id=request_id,
        details=details,
        headers=headers,
        retry_after=retry_after,
    )


def _encode_multipart(
    files: Mapping[str, Any],
    fields: Mapping[str, Any] | None = None,
) -> tuple[bytes, str]:
    """Encode ``multipart/form-data`` payload using stdlib only.

    Each value in ``files`` may be:
    - ``(filename, bytes_or_str_or_fileobj)``
    - ``(filename, bytes_or_str_or_fileobj, content_type)``
    - ``bytes`` / ``str`` / file-like object with ``.read()``
    """
    boundary = f"----NexoraBoundary{uuid.uuid4().hex}"
    chunks: list[bytes] = []

    if fields:
        for name, value in fields.items():
            if value is None:
                continue
            chunks.append(f"--{boundary}\r\n".encode("ascii"))
            chunks.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
            chunks.append(str(value).encode("utf-8"))
            chunks.append(b"\r\n")

    for field_name, spec in files.items():
        filename: str
        content: bytes
        content_type: str | None = None

        if isinstance(spec, tuple):
            if len(spec) == 2:
                filename, data_obj = spec
            elif len(spec) == 3:
                filename, data_obj, content_type = spec
            else:
                raise ValueError(f"Unsupported file tuple for field {field_name!r}: expected 2 or 3 elements.")
        else:
            data_obj = spec
            filename = os.path.basename(getattr(data_obj, "name", "") or f"{field_name}.bin")

        if isinstance(data_obj, bytes):
            content = data_obj
        elif isinstance(data_obj, bytearray):
            content = bytes(data_obj)
        elif isinstance(data_obj, str):
            content = data_obj.encode("utf-8")
        elif hasattr(data_obj, "read"):
            stream: BinaryIO = data_obj
            raw = stream.read()
            content = raw if isinstance(raw, bytes) else str(raw).encode("utf-8")
        else:
            raise TypeError(f"Unsupported file payload type for field {field_name!r}: {type(data_obj).__name__}")

        if not content_type:
            guessed, _ = mimetypes.guess_type(filename)
            content_type = guessed or "application/octet-stream"

        safe_filename = filename.replace('"', "_").replace("\r", "").replace("\n", "")
        chunks.append(f"--{boundary}\r\n".encode("ascii"))
        chunks.append(
            f'Content-Disposition: form-data; name="{field_name}"; filename="{safe_filename}"\r\n'.encode("utf-8")
        )
        chunks.append(f"Content-Type: {content_type}\r\n\r\n".encode("ascii"))
        chunks.append(content)
        chunks.append(b"\r\n")

    chunks.append(f"--{boundary}--\r\n".encode("ascii"))
    return b"".join(chunks), f"multipart/form-data; boundary={boundary}"


def _build_ssl_context(verify_ssl: bool) -> ssl.SSLContext | None:
    if verify_ssl:
        return None
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    return ctx


def _parse_sse_lines(lines: Iterator[str]) -> Iterator[dict[str, Any]]:
    event_type = "message"
    event_id: str | None = None
    retry_ms: int | None = None
    data_lines: list[str] = []

    def _flush() -> dict[str, Any]:
        nonlocal event_type, event_id, retry_ms, data_lines
        raw_data = "\n".join(data_lines)
        parsed_data: Any = raw_data
        if raw_data:
            stripped = raw_data.strip()
            if stripped.startswith(("{", "[", '"')) or stripped in {"true", "false", "null"}:
                try:
                    parsed_data = json.loads(raw_data)
                except json.JSONDecodeError:
                    parsed_data = raw_data
        event: dict[str, Any] = {
            "event": event_type,
            "data": parsed_data,
            "raw": raw_data,
        }
        if event_id is not None:
            event["id"] = event_id
        if retry_ms is not None:
            event["retry"] = retry_ms
        event_type = "message"
        event_id = None
        retry_ms = None
        data_lines = []
        return event

    for raw_line in lines:
        line = raw_line.rstrip("\r\n")
        if line == "":
            if data_lines or event_id is not None or event_type != "message":
                yield _flush()
            continue
        if line.startswith(":"):
            continue
        if ":" in line:
            field_name, field_value = line.split(":", 1)
            if field_value.startswith(" "):
                field_value = field_value[1:]
        else:
            field_name, field_value = line, ""

        if field_name == "event":
            event_type = field_value or "message"
        elif field_name == "data":
            data_lines.append(field_value)
        elif field_name == "id":
            if "\x00" not in field_value:
                event_id = field_value
        elif field_name == "retry":
            try:
                retry_ms = int(field_value)
            except ValueError:
                pass

    if data_lines or event_id is not None or event_type != "message":
        yield _flush()


class HTTPTransport:
    """Reusable stdlib ``urllib.request`` transport with retries, gzip, multipart, SSE, and WS URL builder."""

    def __init__(
        self,
        base_url: str,
        *,
        token: str | None = None,
        timeout: float = 30.0,
        max_retries: int = 3,
        verify_ssl: bool = True,
        default_headers: Mapping[str, str] | None = None,
        user_agent: str = "nexora-sdk/1.0.0",
    ) -> None:
        cleaned = base_url.strip().rstrip("/")
        if not cleaned.startswith(("http://", "https://")):
            raise ValueError("base_url must start with 'http://' or 'https://'.")
        self.base_url = cleaned
        self._token = token
        self.timeout = float(timeout)
        self.max_retries = max(0, int(max_retries))
        self.verify_ssl = bool(verify_ssl)
        self._ssl_context = _build_ssl_context(self.verify_ssl)
        self._user_agent = user_agent
        self._default_headers = _normalize_headers(default_headers)

    @property
    def has_token(self) -> bool:
        return bool(self._token)

    def set_token(self, token: str | None) -> None:
        self._token = token

    def build_url(self, path: str, params: Mapping[str, Any] | None = None) -> str:
        if path.startswith(("http://", "https://")):
            url = path
        else:
            rel = path if path.startswith("/") else f"/{path}"
            url = f"{self.base_url}{rel}"
        query = _encode_query(params)
        if query:
            sep = "&" if "?" in url else "?"
            url = f"{url}{sep}{query}"
        return url

    def ws_url(self, path: str, *, params: Mapping[str, Any] | None = None) -> str:
        """Build a WebSocket URL (``ws://`` or ``wss://``) from ``base_url`` and ``path``."""
        http_url = self.build_url(path, params=params)
        parsed = urllib.parse.urlsplit(http_url)
        scheme = "wss" if parsed.scheme == "https" else "ws"
        return urllib.parse.urlunsplit((scheme, parsed.netloc, parsed.path, parsed.query, parsed.fragment))

    def _prepare_headers(
        self,
        headers: Mapping[str, str] | None = None,
        *,
        accept: str = "application/json",
    ) -> tuple[dict[str, str], str]:
        merged = {
            "Accept": accept,
            "User-Agent": self._user_agent,
        }
        merged.update(self._default_headers)
        if headers:
            merged.update(_normalize_headers(headers))
        if self._token and _get_header_ci(merged, "Authorization") is None:
            merged["Authorization"] = f"Bearer {self._token}"
        request_id = _get_header_ci(merged, "X-Request-Id")
        if not request_id:
            request_id = f"req_{uuid.uuid4().hex}"
            merged["X-Request-Id"] = request_id
        return merged, request_id

    def _prepare_body(
        self,
        *,
        json_body: Any = None,
        data: bytes | str | Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        form_fields: Mapping[str, Any] | None = None,
        compress: bool = False,
        headers: dict[str, str],
    ) -> bytes | None:
        if files is not None:
            if json_body is not None:
                raise ValueError("Cannot pass both 'json_body' and 'files' in the same request.")
            merged_fields = form_fields
            if merged_fields is None and isinstance(data, Mapping):
                merged_fields = data
            body, content_type = _encode_multipart(files, fields=merged_fields)
            headers["Content-Type"] = content_type
        elif json_body is not None:
            body = json.dumps(json_body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            if _get_header_ci(headers, "Content-Type") is None:
                headers["Content-Type"] = "application/json; charset=utf-8"
        elif data is not None:
            if isinstance(data, Mapping):
                body = _encode_query(data).encode("utf-8")
                if _get_header_ci(headers, "Content-Type") is None:
                    headers["Content-Type"] = "application/x-www-form-urlencoded; charset=utf-8"
            else:
                body = data.encode("utf-8") if isinstance(data, str) else bytes(data)
        else:
            return None

        if compress and body is not None:
            body = gzip.compress(body)
            headers["Content-Encoding"] = "gzip"
        return body

    def _backoff_seconds(
        self,
        attempt: int,
        *,
        retry_after: float | None = None,
        short: bool = False,
    ) -> float:
        if retry_after is not None:
            return min(_DEFAULT_MAX_BACKOFF, max(0.0, retry_after))
        if short:
            return min(3.0, 1.0 + random.uniform(0.0, 0.5) * (attempt + 1))
        base = min(_DEFAULT_MAX_BACKOFF, _DEFAULT_MIN_BACKOFF * (2 ** attempt))
        jitter = random.uniform(0.0, min(1.0, base * 0.25))
        return min(_DEFAULT_MAX_BACKOFF, base + jitter)

    def _can_retry(
        self,
        method: str,
        headers: Mapping[str, str],
        err: NexoraAPIError,
        attempt: int,
    ) -> tuple[bool, bool]:
        """Return ``(should_retry, is_short_idempotency_retry)``."""
        if attempt >= self.max_retries:
            return False, False
        if err.status_code == 409 and err.code in _IDEMPOTENCY_RETRY_CODES:
            return True, True
        if err.status_code == 429:
            return True, False
        if err.status_code in _RETRYABLE_STATUS_CODES or err.status_code == 0:
            # Safe idempotent methods, requests with Idempotency-Key, or read/retry actions
            upper = method.upper()
            if upper in {"GET", "HEAD", "PUT", "DELETE", "OPTIONS"}:
                return True, False
            if _get_header_ci(headers, "Idempotency-Key"):
                return True, False
            # Never auto-retry mutating POST without Idempotency-Key on 5xx/timeout unless 429
            return False, False
        return False, False

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        data: bytes | str | Mapping[str, Any] | None = None,
        files: Mapping[str, Any] | None = None,
        form_fields: Mapping[str, Any] | None = None,
        headers: Mapping[str, str] | None = None,
        compress: bool = False,
        timeout: float | None = None,
    ) -> APIResponse:
        upper_method = method.upper()
        url = self.build_url(path, params=params)
        req_headers, request_id = self._prepare_headers(headers)
        body = self._prepare_body(
            json_body=json_body,
            data=data,
            files=files,
            form_fields=form_fields,
            compress=compress,
            headers=req_headers,
        )
        req_timeout = self.timeout if timeout is None else float(timeout)

        attempt = 0
        while True:
            req = urllib.request.Request(
                url,
                data=body,
                headers=req_headers,
                method=upper_method,
            )
            try:
                with urllib.request.urlopen(req, timeout=req_timeout, context=self._ssl_context) as resp:
                    resp_headers = _normalize_headers(resp.headers.items())
                    raw_body = b"" if upper_method == "HEAD" else resp.read()
                    content_type = _get_header_ci(resp_headers, "Content-Type")
                    parsed = None if upper_method == "HEAD" else _decode_response_body(raw_body, content_type)
                    resp_request_id = _get_header_ci(resp_headers, "X-Request-Id") or request_id
                    return APIResponse(
                        status_code=int(resp.status),
                        headers=resp_headers,
                        data=parsed,
                        raw_body=raw_body,
                        request_id=resp_request_id,
                    )
            except urllib.error.HTTPError as exc:
                try:
                    resp_headers = _normalize_headers(exc.headers.items()) if exc.headers else {}
                    raw_body = exc.read() if exc.fp is not None else b""
                finally:
                    exc.close()
                api_err = _build_error(int(exc.code), resp_headers, raw_body, fallback_request_id=request_id)
                should_retry, short = self._can_retry(upper_method, req_headers, api_err, attempt)
                if not should_retry:
                    raise api_err from None
                time.sleep(self._backoff_seconds(attempt, retry_after=api_err.retry_after, short=short))
                attempt += 1
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                reason = getattr(exc, "reason", exc)
                net_err = NexoraAPIError(
                    f"Network error contacting Nexora API: {reason}",
                    status_code=0,
                    code="CONNECTION_ERROR",
                    request_id=request_id,
                )
                should_retry, short = self._can_retry(upper_method, req_headers, net_err, attempt)
                if not should_retry:
                    raise net_err from None
                time.sleep(self._backoff_seconds(attempt, short=short))
                attempt += 1

    def stream_sse(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, Any] | None = None,
        json_body: Any = None,
        headers: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> Iterator[dict[str, Any]]:
        """Stream Server-Sent Events (``text/event-stream``) as parsed event dictionaries."""
        upper_method = method.upper()
        url = self.build_url(path, params=params)
        req_headers, request_id = self._prepare_headers(headers, accept="text/event-stream")
        body = self._prepare_body(json_body=json_body, compress=False, headers=req_headers)
        req_timeout = self.timeout if timeout is None else float(timeout)
        req = urllib.request.Request(url, data=body, headers=req_headers, method=upper_method)

        try:
            resp = urllib.request.urlopen(req, timeout=req_timeout, context=self._ssl_context)
        except urllib.error.HTTPError as exc:
            try:
                resp_headers = _normalize_headers(exc.headers.items()) if exc.headers else {}
                raw_body = exc.read() if exc.fp is not None else b""
            finally:
                exc.close()
            raise _build_error(int(exc.code), resp_headers, raw_body, fallback_request_id=request_id) from None
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            reason = getattr(exc, "reason", exc)
            raise NexoraAPIError(
                redact_sensitive(f"Network error during SSE stream: {reason}"),
                status_code=0,
                code="CONNECTION_ERROR",
                request_id=request_id,
            ) from None

        def _line_iter() -> Iterator[str]:
            try:
                for raw_line in resp:
                    yield raw_line.decode("utf-8", errors="replace")
            finally:
                resp.close()

        return _parse_sse_lines(_line_iter())

    def __repr__(self) -> str:
        token_state = "***REDACTED***" if self._token else None
        return (
            f"HTTPTransport(base_url={self.base_url!r}, token={token_state!r}, "
            f"timeout={self.timeout!r}, max_retries={self.max_retries!r}, verify_ssl={self.verify_ssl!r})"
        )
