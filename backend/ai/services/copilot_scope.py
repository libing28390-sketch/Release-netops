"""Request-local device visibility for Copilot's zero-token query paths.

The HTTP/session layer binds a fresh asset-view scope for each actor. Existing
internal callers that do not bind a scope keep their legacy behavior, while a
bound scope is always enforced against the PostgreSQL ``devices`` table.
"""

from __future__ import annotations

import hashlib
import logging
import re
from contextlib import contextmanager
from contextvars import ContextVar, Token
from typing import Any, Iterator

from core.tenant_policy import tenant_scope_for_user
from database.core import get_db_connection
from services.rack_scope_service import (
    RackScope,
    allowed_resource_scope,
    device_scope_predicate as _rack_device_scope_predicate,
)

logger = logging.getLogger(__name__)

_CURRENT_SCOPE: ContextVar[RackScope | None] = ContextVar("copilot_device_scope", default=None)
_SQL_ALIAS_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def current_scope() -> RackScope | None:
    """Return the scope bound to this request/task, or ``None`` for legacy calls."""

    return _CURRENT_SCOPE.get()


def is_restricted() -> bool:
    """Whether the current binding narrows device visibility below the full CMDB."""
    return scope_is_restricted(current_scope())


def scope_is_restricted(scope: RackScope | None) -> bool:
    """Whether a resolved authorization scope narrows device visibility."""
    if scope is None:
        return False
    return bool(
        scope.tenant_id
        or scope.site_ids is not None
        or scope.device_group_ids is not None
    )


def scope_fingerprint(scope: RackScope) -> str:
    """Return a stable, non-reversible identifier for an authorization scope."""
    if not isinstance(scope, RackScope):
        raise ValueError("A resolved asset scope is required")
    return hashlib.sha256(scope.cache_key.encode("utf-8")).hexdigest()


def scope_label() -> str:
    """A safe human label for the current device query boundary."""

    return "当前授权设备范围" if is_restricted() else "全网"


def device_predicate(alias: str = "d") -> tuple[str, tuple[Any, ...]]:
    """Build the current scope predicate for a ``devices`` table alias.

    ``device_scope_predicate`` intentionally handles site and device-group
    grants. Tenant isolation is a separate part of ``RackScope`` and must be
    added here so callers do not mistake a tenant-only scope for global access.
    """

    if not _SQL_ALIAS_RE.fullmatch(alias or ""):
        raise ValueError("Invalid SQL alias for Copilot device scope")

    scope = current_scope()
    if scope is None:
        return "", ()

    predicate, params = _rack_device_scope_predicate(scope, device_alias=alias)
    clauses = [predicate] if predicate else []
    values = list(params)
    if scope.tenant_id:
        clauses.append(f"COALESCE({alias}.tenant_id, 'tenant-default') = ?")
        values.append(scope.tenant_id)
    return " AND ".join(clauses), tuple(values)


def _fail_closed_scope(user: dict[str, Any]) -> RackScope:
    try:
        tenant_id = tenant_scope_for_user(user)
    except Exception:
        tenant_id = None
    return RackScope(tenant_id=tenant_id, site_ids=(), device_group_ids=())


def resolve_scope(user: dict[str, Any]) -> RackScope:
    """Resolve a fresh ``asset/view`` scope for this authenticated actor.

    Copilot's operational facts are device-backed, so this deliberately uses
    the same ``asset`` resource vocabulary as CMDB and monitoring. Missing or
    malformed actor data and scope lookup errors fail closed.
    """

    if not isinstance(user, dict):
        return RackScope(site_ids=(), device_group_ids=())
    try:
        with get_db_connection() as conn:
            return allowed_resource_scope(conn, user, "asset", "view")
    except Exception as exc:
        logger.warning("Copilot device scope lookup failed: %s", type(exc).__name__)
        return _fail_closed_scope(user)


@contextmanager
def use_scope(scope: RackScope) -> Iterator[RackScope]:
    """Bind a previously resolved scope for one request or stream lifetime."""

    if not isinstance(scope, RackScope):
        scope = RackScope(site_ids=(), device_group_ids=())
    token: Token[RackScope | None] = _CURRENT_SCOPE.set(scope)
    try:
        yield scope
    finally:
        _CURRENT_SCOPE.reset(token)


@contextmanager
def for_actor(user: dict[str, Any]) -> Iterator[RackScope]:
    """Resolve and bind the actor's current PostgreSQL asset-view scope."""

    with use_scope(resolve_scope(user)) as scope:
        yield scope


def visible_device(device_id: Any) -> bool:
    """Check that a device ID exists inside the currently bound scope.

    Unbound legacy callers keep their historical trust boundary. A bound
    global scope verifies existence; a restricted scope also applies tenant,
    site, and device-group predicates. Query failures deny access.
    """

    normalized_id = str(device_id or "").strip()
    if not normalized_id:
        return False
    if current_scope() is None:
        return True

    predicate, params = device_predicate("d")
    where = ["d.id = ?"]
    values: list[Any] = [normalized_id]
    if predicate:
        where.append(f"({predicate})")
        values.extend(params)
    try:
        with get_db_connection() as conn:
            row = conn.execute(
                f"SELECT 1 FROM devices d WHERE {' AND '.join(where)} LIMIT 1",
                tuple(values),
            ).fetchone()
        return row is not None
    except Exception as exc:
        logger.warning("Copilot device visibility lookup failed: %s", type(exc).__name__)
        return False

