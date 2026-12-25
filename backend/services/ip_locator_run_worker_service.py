"""Durable workers for PostgreSQL-backed V2 locator runs."""
from __future__ import annotations
import asyncio, logging, os, socket, threading, uuid
from datetime import datetime, timedelta, timezone
from typing import Any
from core.config import settings
from services.ip_locator_task_service import ( claim_locator_run, claim_locator_runs, renew_locator_run_lease, save_locator_run_result,)
from services.ip_locator_trace_service import add_legacy_compatibility, trace_ip
logger = logging.getLogger(__name__)
_active_locator_run_tasks: set[asyncio.Task[Any]] = set()
_VALID_STATUSES = {"completed", "partial", "failed", "needs_context"}

def _worker_id() -> str:
    return f"ip-locator:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

def _utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)

def _capacity() -> int:
    return max(1, int(getattr(settings, "IP_LOCATOR_CLI_GLOBAL_CONCURRENCY", 5)))

def _parse_utc(value: Any) -> datetime | None:
    try:
        dt = datetime.fromisoformat(str(value or "").replace("Z", "+00:00"))
        return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)
    except (TypeError, ValueError):
        return None

def _run_claimed(run: dict[str, Any]) -> dict[str, Any] | None:
    run_id, worker, token = (str(run.get(k) or "") for k in ("id", "claim_lease_owner", "claim_lease_token"))
    if not (run_id and worker and token):
        return None
    heartbeat_stop, lease_lost = threading.Event(), threading.Event()
    def heartbeat() -> None:
        while not heartbeat_stop.wait(10):
            try:
                if renew_locator_run_lease(run_id, worker_id=worker, lease_token=token, lease_seconds=30):
                    continue
            except Exception as exc:
                logger.warning("[IPLocatorV2] run lease heartbeat failed (%s)", type(exc).__name__)
            lease_lost.set()
            return
    thread = threading.Thread(target=heartbeat, name="ip-locator-run-lease", daemon=True)
    thread.start()
    try:
        now, dl = _utc_now(), _parse_utc(run.get("deadline_at"))
        rem = max(1, int((dl - now).total_seconds())) if dl else max(1, int(getattr(settings, "IP_LOCATOR_TASK_DEADLINE_SECONDS", 180)))
        result = trace_ip(
            str(run.get("target_ip") or ""), durable_run_id=run_id, run_owner_id=str(run.get("owner_id") or ""),
            cancel_check=lease_lost.is_set, tenant_id=str(run.get("tenant_id") or "tenant-default"),
            start_device_id=str(run.get("start_device_id") or ""), site_id=str(run.get("site_id") or ""),
            network_domain_id=str(run.get("network_domain_id") or ""), vrf=str(run.get("vrf_name") or "default"),
            force_refresh=bool(run.get("force_refresh")), deadline_seconds=rem,
            authorized_device_ids=list((run.get("stats") or {}).get("authorized_device_ids") or []),
        )
        if lease_lost.is_set():
            logger.warning("[IPLocatorV2] run %s lost its lease; result will not be committed", run_id)
            return None
        result = add_legacy_compatibility(result)
        status = str(result.get("status") or "failed")
        status = status if status in _VALID_STATUSES else "failed"
        gen_at, fresh_sec = _utc_now(), int(getattr(settings, "IP_LOCATOR_RESULT_FRESH_SECONDS", 120))
        fresh_until, ev_at = gen_at + timedelta(seconds=fresh_sec), _parse_utc(result.get("evidence_collected_at"))
        if ev_at:
            fresh_until = max(gen_at, min(fresh_until, ev_at + timedelta(seconds=fresh_sec)))
        return save_locator_run_result(
            run_id, result=result, status=status, owner_id=None,
            stats={"conclusion": result.get("conclusion"), "queried_devices": result.get("queried_devices") or {},  "coverage_gaps": result.get("coverage_gaps") or []},
            error_code=(result.get("errors") or [""])[0] if status == "failed" else "",
            error_message="IP 定位执行失败" if status == "failed" else "",
            generated_at=gen_at, fresh_until=fresh_until, retain_until=gen_at + timedelta(days=30),
            lease_owner=worker, lease_token=token,
        )
    except Exception as exc:
        logger.error("[IPLocatorV2] run %s failed: %s", run_id, type(exc).__name__)
        try:
            return save_locator_run_result(
                run_id, result={}, status="failed", owner_id=None, error_code="TRACE_FAILED",
                error_message="IP 定位执行失败", lease_owner=worker, lease_token=token,
            )
        except Exception as pe:
            logger.error("[IPLocatorV2] failed to persist run failure (%s)", type(pe).__name__)
            return None
    finally:
        heartbeat_stop.set()
        thread.join(timeout=1)

def _on_locator_run_task_done(task: asyncio.Task[Any]) -> None:
    _active_locator_run_tasks.discard(task)
    if not task.cancelled():
        try:
            task.result()
        except Exception as exc:
            logger.error("[IPLocatorV2] dispatched run task failed (%s)", type(exc).__name__)

def run_locator_run_by_id(run_id: str) -> None:
    claimed = claim_locator_run(run_id, worker_id=_worker_id(), max_active_runs=_capacity(), lease_seconds=30)
    if claimed:
        _run_claimed(claimed)

async def process_pending_locator_runs() -> int:
    cap = _capacity()
    claimed = await asyncio.to_thread(claim_locator_runs, worker_id=_worker_id(), limit=cap, max_active_runs=cap, lease_seconds=30)
    for run in claimed:
        task = asyncio.create_task(asyncio.to_thread(_run_claimed, run), name=f"ip-locator-run:{str(run.get('id') or 'unknown')}")
        _active_locator_run_tasks.add(task)
        task.add_done_callback(_on_locator_run_task_done)
    return len(claimed)
__all__ = ["process_pending_locator_runs", "run_locator_run_by_id"]
