"""Secure storage and deployment egress checks for provider proxy URLs."""

from __future__ import annotations

import re
from urllib.parse import urlsplit

from ai.security.crypto import (
    ProviderProxyDecryptError,
    decrypt_provider_proxy_url,
    encrypt_provider_proxy_url,
)
from ai.security.gateway import deployment_endpoint_allowed, endpoint_host
from core.config import settings


_SUPPORTED_SCHEMES = frozenset({"http", "https", "socks5", "socks5h"})
_HOST_LABEL = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?$", re.IGNORECASE)


class ProviderProxySecurityError(RuntimeError):
    """A proxy URL is invalid, cannot be resolved, or violates deployment policy."""

    code = "AI_PROVIDER_PROXY_BLOCKED"


class ProviderProxyStorageError(RuntimeError):
    """A proxy URL could not be encrypted for safe persistence."""

    code = "AI_PROVIDER_PROXY_ENCRYPT_FAILED"


def _parse_proxy_url(raw_url: object) -> tuple[str, int | None, bool]:
    if not isinstance(raw_url, str):
        raise ProviderProxySecurityError("Provider proxy URL is invalid")
    if not raw_url or raw_url != raw_url.strip() or len(raw_url) > 4096:
        raise ProviderProxySecurityError("Provider proxy URL is invalid")
    if any(ord(char) < 33 or ord(char) == 127 for char in raw_url):
        raise ProviderProxySecurityError("Provider proxy URL is invalid")
    if re.search(r"%(?![0-9a-fA-F]{2})", raw_url):
        raise ProviderProxySecurityError("Provider proxy URL is invalid")

    try:
        parsed = urlsplit(raw_url)
        scheme = parsed.scheme.lower()
        host = parsed.hostname or ""
        port = parsed.port
    except ValueError:
        raise ProviderProxySecurityError("Provider proxy URL is invalid") from None

    if scheme not in _SUPPORTED_SCHEMES or not parsed.netloc or parsed.netloc.endswith(":") or not host:
        raise ProviderProxySecurityError("Provider proxy URL is invalid")
    if port is not None and not 1 <= port <= 65535:
        raise ProviderProxySecurityError("Provider proxy URL is invalid")

    try:
        host = host.encode("idna").decode("ascii").lower()
    except UnicodeError:
        raise ProviderProxySecurityError("Provider proxy URL is invalid") from None
    if ":" in host:
        # urlsplit validates brackets, and IPv6 literals contain colons.  Do
        # not apply DNS-label validation to those literals.
        if not re.fullmatch(r"[0-9a-f:.%]+", host):
            raise ProviderProxySecurityError("Provider proxy URL is invalid")
    elif len(host) > 253 or any(not _HOST_LABEL.fullmatch(label) for label in host.rstrip(".").split(".")):
        raise ProviderProxySecurityError("Provider proxy URL is invalid")

    return host, port, "@" in parsed.netloc


def safe_provider_proxy_summary(raw_url: str) -> str:
    """Return the only proxy URL fields permitted in cleartext storage."""
    host, port, _has_userinfo = _parse_proxy_url(raw_url)
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    scheme = urlsplit(raw_url).scheme.lower()
    return f"{scheme}://{host}{':' + str(port) if port is not None else ''}"


def store_provider_proxy_url(raw_url: str | None, provider_id: str) -> tuple[str | None, str | None]:
    """Return a safe cleartext summary and a provider-bound ciphertext.

    The complete URL, including userinfo and any URL metadata, is encrypted.
    Only scheme, host, and port are returned for the legacy/public column.
    """
    if raw_url is None or (isinstance(raw_url, str) and not raw_url.strip()):
        return None, None
    safe_proxy_url = safe_provider_proxy_summary(raw_url)
    try:
        encrypted_proxy_url = encrypt_provider_proxy_url(raw_url, provider_id=provider_id)
    except Exception:
        raise ProviderProxyStorageError("Provider proxy URL could not be encrypted") from None
    if not encrypted_proxy_url:
        raise ProviderProxyStorageError("Provider proxy URL could not be encrypted")
    return safe_proxy_url, encrypted_proxy_url


def resolve_provider_proxy_url(
    safe_proxy_url: str | None,
    encrypted_proxy_url: str | None,
    provider_id: str,
) -> str | None:
    """Resolve stored proxy configuration, preferring its encrypted value.

    Compatibility is limited to old cleartext values containing only a
    scheme, host, and port.  A legacy value containing credentials, path,
    query, or fragment data is rejected instead of being used as a fallback.
    """
    if encrypted_proxy_url:
        try:
            raw_url = decrypt_provider_proxy_url(encrypted_proxy_url, provider_id=provider_id)
            if not raw_url:
                raise ProviderProxySecurityError("Stored provider proxy URL is unavailable")
            _parse_proxy_url(raw_url)
            return raw_url
        except (ProviderProxyDecryptError, ProviderProxySecurityError):
            raise ProviderProxySecurityError("Stored provider proxy URL is unavailable") from None

    if safe_proxy_url is None or not str(safe_proxy_url).strip():
        return None
    legacy_url = str(safe_proxy_url)
    try:
        _host, _port, has_userinfo = _parse_proxy_url(legacy_url)
        parsed = urlsplit(legacy_url)
        has_query_or_fragment_delimiter = "?" in legacy_url or "#" in legacy_url
    except ProviderProxySecurityError:
        raise ProviderProxySecurityError("Stored provider proxy URL is unavailable") from None
    if has_userinfo or parsed.path or parsed.query or parsed.fragment or has_query_or_fragment_delimiter:
        raise ProviderProxySecurityError("Stored provider proxy URL is unavailable")
    return legacy_url


def assert_provider_proxy_allowed(proxy_url: str | None) -> None:
    """Require a configured proxy to match the deployment egress allowlist."""
    if proxy_url is None or (isinstance(proxy_url, str) and not proxy_url.strip()):
        return
    try:
        _parse_proxy_url(proxy_url)
    except ProviderProxySecurityError:
        raise

    allowlist = str(getattr(settings, "AI_PROVIDER_ENDPOINT_ALLOWLIST", "") or "")
    if not any(item.strip() for item in allowlist.split(",")):
        raise ProviderProxySecurityError(
            "Provider proxy requires a non-empty AI_PROVIDER_ENDPOINT_ALLOWLIST"
        )
    if not endpoint_host(proxy_url) or not deployment_endpoint_allowed(proxy_url):
        raise ProviderProxySecurityError("Provider proxy is outside the deployment allowlist")


__all__ = [
    "ProviderProxySecurityError",
    "ProviderProxyStorageError",
    "assert_provider_proxy_allowed",
    "resolve_provider_proxy_url",
    "safe_provider_proxy_summary",
    "store_provider_proxy_url",
]
