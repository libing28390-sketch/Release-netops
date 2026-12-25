"""Shared PostgreSQL query tasks for read-only IP locator CLI operations."""
from __future__ import annotations
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib, inspect, json, logging, os, socket, threading, time, uuid
from typing import Any, Callable, Mapping
from core.config import settings
from services.ip_locator_session_pool import get_ip_locator_session_pool
logger = logging.getLogger(__name__)
_CLI_TASK_LEASE_SECONDS = 90
_CLI_TASK_HEARTBEAT_SECONDS = 10
_CLI_TASK_COMPLETED_SHARE_SECONDS = 2
_CLI_TASK_MAX_RESULT_BYTES = 2_000_000
_CTX_STRING_DEFAULTS = (
    ("tenant_id", "tenant-default"), ("scope_hash", ""), ("network_domain_id", ""), ("site_id", ""),
    ("vrf_name", "default"), ("start_device_id", ""), ("target_ip", ""), ("target_mac", ""),
    ("bridge_domain", ""), ("authorization_scope_hash", ""),
)

class LocatorCLIQueryError(TimeoutError):
    """A shared, read-only locator query failed or missed its deadline."""

class LocatorCLIQueryCancelled(LocatorCLIQueryError):
    """The parent trace was cancelled while awaiting a shared CLI query."""

@dataclass(frozen=True)
class LocatorCLIResult:
    value: Any
    status: dict[str, Any]
    collected_at: str
    task_id: str
    source: str = "ssh_cli"

def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()

def _worker_id() -> str:
    return f"ip-locator-query:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"

def _json_value(v: Any) -> Any:
    if v is None or isinstance(v, (str, int, float, bool)):
        return v
    if isinstance(v, Mapping):
        return {str(k): _json_value(item) for k, item in v.items()}
    return [_json_value(i) for i in v] if isinstance(v, (list, tuple)) else str(v)

def _fallback_operation_version(kind: str, op: str, dev: Mapping[str, Any], target: Mapping[str, Any], cb: Callable[[], Any]) -> str:
    try:
        impl = inspect.getsource(cb)
    except (OSError, TypeError):
        code = getattr(cb, "__code__", None)
        impl = repr((getattr(cb, "__module__", ""), getattr(cb, "__qualname__", ""),  getattr(code, "co_code", b"").hex(), getattr(code, "co_consts", ())))
    mat = {
        "kind": kind, "operation": str(op or "").lower(),
        "platform": str(dev.get("platform") or target.get("platform") or "").lower(),
        "profile_id": str(dev.get("platform_profile_id") or target.get("platform_profile_id") or target.get("profile_id") or ""),
        "target_mode": str(target.get("snapshot") or "targeted"),
        "command_digest": hashlib.sha256(str(target.get("command") or "").encode("utf-8")).hexdigest(),
        "implementation": impl,
    }
    return f"locator-{kind}:{hashlib.sha256(json.dumps(mat, ensure_ascii=False, sort_keys=True, separators=(',', ':')).encode('utf-8')).hexdigest()}"

def _check_cancel(ctx: Mapping[str, Any]) -> None:
    check = ctx.get("cancel_check")
    if callable(check) and check():
        raise LocatorCLIQueryCancelled("locator run is no longer active")

def _lease_heartbeat(task_id: str, worker_id: str, token: str, stop: threading.Event, lost: threading.Event) -> None:
    from services.ip_locator_task_service import renew_locator_task
    while not stop.wait(_CLI_TASK_HEARTBEAT_SECONDS):
        try:
            if renew_locator_task(task_id, worker_id=worker_id, lease_token=token, lease_seconds=_CLI_TASK_LEASE_SECONDS):
                continue
        except Exception as exc:
            logger.warning("[IPLocator] query-task heartbeat failed (%s)", type(exc).__name__)
        lost.set()
        return

def _parse_vlan(raw: Any) -> int | None:
    try:
        v = int(raw) if raw not in (None, "") else None
        return v if v is not None and 0 <= v <= 4_294_967_295 else None
    except (TypeError, ValueError):
        return None

def run_locator_cli_query( device: dict[str, Any], operation: str, callback: Callable[[], Any], *, task_context: Mapping[str, Any], wait_seconds: int,) -> LocatorCLIResult:
    """Enqueue/share one scoped query, then claim and execute it under leases."""
    from services.ip_locator_task_service import ( LocatorTaskError, claim_locator_task, complete_locator_task, enqueue_locator_task, get_locator_task,)
    dev_id = str(device.get("id") or "").strip()
    if not dev_id:
        raise LocatorCLIQueryError("managed device identity is required for locator CLI")
    wait_budget = max(1, int(wait_seconds))
    deadline, run_id = time.monotonic() + wait_budget, str(task_context.get("durable_run_id") or "").strip()
    qtarget = {"platform": str(device.get("platform") or ""), "platform_profile_id": str(device.get("platform_profile_id") or ""), **dict(task_context.get("target") or {})}
    enqueue_kwargs = {
        **{k: str(task_context.get(k) or default) for k, default in _CTX_STRING_DEFAULTS},
        "run_id": run_id or None, "owner_id": str(task_context.get("run_owner_id") or "").strip() or None,
        "relation_role": f"cli:{str(operation or '').lower()}", "required": False, "operation": operation,
        "mode": "force_refresh" if task_context.get("force_refresh") else "normal",
        "deployment_id": str(task_context.get("deployment_id") or getattr(settings, "IP_LOCATOR_REDIS_NAMESPACE", "nexora:production:locator:v1")),
        "device_id": dev_id, "vlan_id": _parse_vlan(task_context.get("vlan_id")), "target": qtarget,
        "action_version": str(task_context.get("action_version") or "").strip() or _fallback_operation_version("action", operation, device, qtarget, callback),
        "parser_version": str(task_context.get("parser_version") or "").strip() or _fallback_operation_version("parser", operation, device, qtarget, callback),
        "deadline_seconds": wait_budget, "requeue_completed_after_seconds": _CLI_TASK_COMPLETED_SHARE_SECONDS,
        "payload": {"platform": str(device.get("platform") or ""), "command": str(qtarget.get("command") or ""), "target": qtarget},
    }
    try:
        task_id = str((enqueue_locator_task(**enqueue_kwargs)).get("id") or "").strip()
    except Exception as exc:
        logger.warning("[IPLocator] query-task enqueue failed (%s)", type(exc).__name__)
        raise LocatorCLIQueryError("unable to queue locator CLI query") from exc
    if not task_id:
        raise LocatorCLIQueryError("locator query task has no identifier")
    worker_id = _worker_id()
    def execute_claimed(claimed: Mapping[str, Any]) -> LocatorCLIResult:
        token = str(claimed.get("lease_token") or "")
        if not token:
            raise LocatorTaskError("claimed locator task is missing its ownership token")
        stop, lost = threading.Event(), threading.Event()
        t = threading.Thread(target=_lease_heartbeat, args=(task_id, worker_id, token, stop, lost), name="ip-locator-query-lease", daemon=True)
        t.start()
        try:
            _check_cancel(task_context)
            out = get_ip_locator_session_pool().run(device, callback, task_id=task_id, run_id=run_id, wait_seconds=max(1, int(deadline - time.monotonic())))
            _check_cancel(task_context)
            if lost.is_set():
                raise LocatorCLIQueryError("locator CLI query lease was lost")
            col_at = _utc_now_iso()
            st = getattr(out, "status", {}) or {}
            safe_st = dict(st) if isinstance(st, Mapping) else {}
            payload = {"value": _json_value(out), "status": _json_value(safe_st), "collected_at": col_at, "source": "ssh_cli"}
            if len(json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")) > _CLI_TASK_MAX_RESULT_BYTES:
                raise LocatorCLIQueryError("locator CLI output exceeds the bounded task result size")
            done = complete_locator_task(task_id, worker_id=worker_id, lease_token=token, success=True, result=payload)
            if done is None or str(done.get("status") or "") != "succeeded":
                raise LocatorCLIQueryError("locator CLI task was cancelled or fenced before completion")
            return LocatorCLIResult(value=payload["value"], status=safe_st, collected_at=col_at, task_id=task_id, source="ssh_cli")
        except Exception as exc:
            try:
                complete_locator_task(task_id, worker_id=worker_id, lease_token=token, success=False, error_code=type(exc).__name__[:80], error_message="只读设备查询失败")
            except Exception as pe:
                logger.warning("[IPLocator] query-task failure persist failed (%s)", type(pe).__name__)
            raise
        finally:
            stop.set()
            t.join(timeout=1)
    while time.monotonic() < deadline:
        _check_cancel(task_context)
        try:
            cur = get_locator_task(task_id)
        except Exception as exc:
            logger.warning("[IPLocator] shared query result read failed (%s)", type(exc).__name__)
            raise LocatorCLIQueryError("unable to read shared locator CLI result") from exc
        if cur is None:
            raise LocatorCLIQueryError("shared locator CLI task disappeared")
        status = str(cur.get("status") or "")
        if status == "succeeded":
            rp = cur.get("result")
            if isinstance(rp, dict) and "value" in rp:
                return LocatorCLIResult(
                    value=rp.get("value"), status=rp.get("status") if isinstance(rp.get("status"), dict) else {},
                    collected_at=str(rp.get("collected_at") or cur.get("completed_at") or _utc_now_iso()),
                    task_id=task_id, source=str(rp.get("source") or "shared_cli_task"),
                )
            task_id = str(enqueue_locator_task(**{**enqueue_kwargs, "force_requeue": True, "requeue_completed_after_seconds": None}).get("id") or task_id)
            continue
        if status in {"failed", "cancelled", "expired"}:
            raise LocatorCLIQueryError("shared locator CLI task did not complete successfully")
        lease_until, should_claim, rem = cur.get("lease_until"), status == "pending", None
        if status == "running" and lease_until:
            try:
                dt = datetime.fromisoformat(str(lease_until).replace("Z", "+00:00"))
                rem = (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).timestamp() - time.time()
                should_claim = rem <= 0
            except (TypeError, ValueError):
                should_claim = True
        if should_claim:
            try:
                claimed = claim_locator_task(worker_id=worker_id, task_id=task_id, lease_seconds=_CLI_TASK_LEASE_SECONDS)
            except Exception as exc:
                logger.warning("[IPLocator] query-task claim failed (%s)", type(exc).__name__)
                raise LocatorCLIQueryError("unable to claim locator CLI query") from exc
            if claimed is not None:
                return execute_claimed(claimed)
            delay = 0.2
        else:
            delay = min(1.0, max(0.2, rem)) if (status == "running" and rem is not None) else 0.5
        time.sleep(min(delay, max(0.01, deadline - time.monotonic())))
    raise LocatorCLIQueryError("timed out waiting for shared locator CLI task")
__all__ = ["LocatorCLIQueryCancelled", "LocatorCLIQueryError", "LocatorCLIResult", "run_locator_cli_query"]
