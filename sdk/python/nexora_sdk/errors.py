"""Typed exceptions and redaction helpers for the Nexora Python SDK."""
from __future__ import annotations

import re
from typing import Any

_TOKEN_RE = re.compile(r"\b(nxk_(?:live|test)_)[A-Za-z0-9._-]+\b")
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)


def redact_sensitive(text: str) -> str:
    """Redact API keys and bearer tokens from logs, reprs, and error strings."""
    if not text:
        return text
    masked = _TOKEN_RE.sub(r"\1***REDACTED***", text)
    masked = _BEARER_RE.sub(r"\1***REDACTED***", masked)
    return masked


class NexoraAPIError(Exception):
    """Structured error raised for non-2xx HTTP responses or transport failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int = 0,
        code: str = "HTTP_ERROR",
        request_id: str | None = None,
        details: list[Any] | None = None,
        headers: dict[str, str] | None = None,
        retry_after: float | None = None,
    ) -> None:
        safe_message = redact_sensitive(message)
        super().__init__(safe_message)
        self.status_code = status_code
        self.code = code
        self.message = safe_message
        self.request_id = request_id
        self.details: list[Any] = list(details) if details is not None else []
        self.headers: dict[str, str] = dict(headers) if headers is not None else {}
        self.retry_after = retry_after

    def __str__(self) -> str:
        parts = [f"[{self.status_code} {self.code}]" if self.status_code else f"[{self.code}]", self.message]
        if self.request_id:
            parts.append(f"(request_id={self.request_id})")
        return " ".join(parts)

    def __repr__(self) -> str:
        return (
            f"NexoraAPIError(status_code={self.status_code!r}, code={self.code!r}, "
            f"message={self.message!r}, request_id={self.request_id!r}, "
            f"retry_after={self.retry_after!r})"
        )
