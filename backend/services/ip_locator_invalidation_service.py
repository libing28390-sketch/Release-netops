"""PG outbox consumer for Redis result-cache invalidation."""
from __future__ import annotations
import logging, os, uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from services.ip_locator_cache_service import get_locator_cache
from services.ip_locator_task_service import claim_locator_invalidation, complete_locator_invalidation
logger = logging.getLogger(__name__)

def _invalidation_prefixes(cache: Any, event: dict[str, Any]) -> list[str]:
    scope = str(event.get("scope_hash") or "").strip()
    if not scope:
        raise ValueError("invalidation scope is missing")
    payload = event.get("payload") if isinstance(event.get("payload"), dict) else {}
    kind = str(payload.get("observation_kind") or "").strip().lower()
    target_ip = str(payload.get("target_ip") or "").strip()
    key = cache.build_key("result", scope, target_ip) if (kind in {"route", "arp", "path"} and target_ip) else cache.build_key("result", scope)
    return [f"{key}:"]

def process_pending_locator_invalidations(*, limit: int = 50) -> int:
    """Consume a bounded batch, retrying when Redis cannot be reached."""
    worker_id, processed = f"locator-invalidation:{os.getpid()}:{uuid.uuid4().hex[:12]}", 0
    for _ in range(max(1, min(500, int(limit)))):
        event = claim_locator_invalidation(worker_id=worker_id)
        if not event:
            break
        success, error_kind, retry_at = False, "", None
        try:
            cache = get_locator_cache()
            if (str(getattr(cache, "backend", "")) == "redis"
                    and str(getattr(cache.settings, "REDIS_URL", "") or "").strip()
                    and str(getattr(cache, "namespace", "") or "").strip()):
                for prefix in _invalidation_prefixes(cache, event):
                    if cache.delete_prefix(prefix, batch_size=100) is None:
                        raise ConnectionError("redis_invalidation_unavailable")
            success = True
        except Exception as exc:
            error_kind = type(exc).__name__
            retry_at = datetime.now(timezone.utc) + timedelta(seconds=min(300, 2 ** min(max(1, int(event.get("attempts") or 1)), 8)))
            logger.warning("[IPLocatorV2] result invalidation deferred (%s)", error_kind)
        if complete_locator_invalidation(
            str(event.get("id") or ""), worker_id=worker_id, lease_token=str(event.get("lease_token") or ""),
            success=success, error_message=error_kind, retry_at=retry_at,
        ):
            processed += 1
    return processed
__all__ = ["process_pending_locator_invalidations"]
