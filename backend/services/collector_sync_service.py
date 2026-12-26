"""Automatic synchronization of monitoring collector targets from CMDB.

Provides automatic compile and publish for monitoring collectors whenever CMDB
devices or physical assets change, on system startup, and via scheduled sweeps,
eliminating the need for manual operator intervention.
"""
from __future__ import annotations
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import Any
import uuid
from database import get_db_connection
logger = logging.getLogger(__name__)
_sync_lock = threading.Lock()
_debounce_timer: threading.Timer | None = None
_timer_lock = threading.Lock()
# Review #40: a steady stream of triggers must not postpone the sync forever.
_debounce_pending_since: float | None = None
DEBOUNCE_MAX_WAIT_SECONDS = 60.0


def _monitoring_entitlement_allowed() -> tuple[bool, int, str]:
    """Check live policy_revision-aware monitoring entitlement (fail closed)."""
    from core.device_access_policy import can_access_device
    from core.license import get_license_status, get_live_policy_revision

    try:
        live_rev = int(get_live_policy_revision())
    except Exception:
        return False, 0, "policy_state_unavailable"
    try:
        status = get_license_status(force_refresh=False)
        if int(getattr(status, "policy_revision", 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
    except Exception:
        return False, live_rev, "license_status_unavailable"
    eff_state = str(getattr(status, "effective_state", "") or "")
    if not eff_state and callable(getattr(status, "_resolved_effective_state", None)):
        eff_state = str(status._resolved_effective_state() or "")
    if not bool(getattr(status, "valid", False)) or eff_state in {"minimal_recovery", "expired_readonly"}:
        return False, live_rev, eff_state or str(getattr(status, "error_code", "") or "license_invalid")
    has_mod = getattr(status, "has_module", None)
    if not callable(has_mod) or not has_mod("monitoring"):
        return False, live_rev, "missing_module:monitoring"
    if not can_access_device(status, "monitoring", protocol="snmp", write=False):
        return False, live_rev, "device_access_denied:snmp"
    return True, live_rev, eff_state or "active"


def _atomic_write_text(path: Path, content: str) -> None:
    tmp = path.with_name(f".{path.name}.tmp-{uuid.uuid4().hex[:10]}")
    try:
        tmp.write_text(content, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _revoke_active_collector_targets(*, policy_revision: int, reason: str) -> dict[str, Any]:
    """Clear stale active collector target files and disable active assignments without deleting history."""
    cleared_files = 0
    updated_states = 0
    disabled_assignments = 0
    db_error = ""
    vmagent_reload: bool | None = None
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    try:
        conn = get_db_connection()
        try:
            cur = conn.execute(
                "UPDATE monitoring_collection_assignments SET enabled = 0, updated_at = ? WHERE enabled != 0",
                (now_iso,),
            )
            disabled_assignments = max(0, int(getattr(cur, "rowcount", 0) or 0))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()
    except Exception as exc:
        db_error = type(exc).__name__
        logger.warning("[CollectorAutoSync] Failed to disable monitoring assignments on license pause (%s)", db_error)

    try:
        from api import monitoring_v1
        base_root = Path(monitoring_v1._artifact_base_root())
    except Exception:
        base_root = Path(os.environ.get("MONITORING_ARTIFACT_ROOT") or os.path.join(os.getcwd(), "artifacts", "monitoring"))

    candidate_roots: list[Path] = []
    if base_root.is_dir():
        candidate_roots.append(base_root)
        collectors_dir = base_root / "collectors"
        if collectors_dir.is_dir():
            for child in sorted(collectors_dir.iterdir()):
                if child.is_dir():
                    candidate_roots.append(child)

    for root in candidate_roots:
        runtime_dir = root / "runtime"
        targets_dir = runtime_dir / "vmagent" / "targets"
        root_cleared = 0
        if targets_dir.is_dir():
            for target_file in sorted(targets_dir.iterdir()):
                if not target_file.is_file() or target_file.suffix.lower() not in {".yml", ".yaml"}:
                    continue
                try:
                    existing = target_file.read_text(encoding="utf-8")
                except OSError:
                    existing = None
                if existing is None or existing.strip() != "[]":
                    try:
                        _atomic_write_text(target_file, "[]\n")
                        cleared_files += 1
                        root_cleared += 1
                    except OSError as exc:
                        logger.warning("[CollectorAutoSync] Failed to clear stale target file %s (%s)", target_file.name, type(exc).__name__)
        state_path = runtime_dir / "current_version.json"
        if root_cleared > 0 or state_path.is_file():
            existing_state: dict[str, Any] = {}
            if state_path.is_file():
                try:
                    loaded = json.loads(state_path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        existing_state = loaded
                except (OSError, ValueError, TypeError):
                    existing_state = {}
            if root_cleared > 0 or existing_state.get("status") != "PAUSED_LICENSE":
                version_val = existing_state.get("config_version")
                paused_state = {
                    **existing_state,
                    "config_version": version_val if isinstance(version_val, int) and not isinstance(version_val, bool) else 0,
                    "status": "PAUSED_LICENSE",
                    "policy_revision": int(policy_revision),
                    "reason": reason,
                    "revoked_at": now_iso,
                }
                try:
                    runtime_dir.mkdir(parents=True, exist_ok=True)
                    _atomic_write_text(state_path, json.dumps(paused_state, indent=2) + "\n")
                    updated_states += 1
                except OSError as exc:
                    logger.warning("[CollectorAutoSync] Failed to update paused runtime state %s (%s)", state_path, type(exc).__name__)

    if cleared_files > 0:
        try:
            from api import monitoring_v1
            vmagent_reload = bool(monitoring_v1._reload_vmagent_config())
        except Exception as exc:
            vmagent_reload = False
            logger.warning("[CollectorAutoSync] vmagent reload after target revocation failed (%s)", type(exc).__name__)

    result: dict[str, Any] = {
        "status": "PAUSED_LICENSE",
        "reason": reason,
        "policy_revision": int(policy_revision),
        "disabled_assignments": disabled_assignments,
        "cleared_target_files": cleared_files,
        "updated_runtime_states": updated_states,
        "vmagent_reload": vmagent_reload,
        "results": [],
    }
    if db_error:
        result["db_error"] = db_error
    return result


def _restore_collector_assignments(collector_id: str, config_version: int) -> int:
    """Re-enable assignments belonging to an unchanged published collector version."""
    if not collector_id or int(config_version) < 1:
        return 0
    now_iso = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
    conn = get_db_connection()
    try:
        cur = conn.execute(
            """UPDATE monitoring_collection_assignments AS a
                  SET enabled = 1, updated_at = ?
                 FROM monitoring_collection_assignment_versions AS v
                WHERE a.id = v.assignment_id
                  AND a.collector_id = v.collector_id
                  AND v.collector_id = ?
                  AND v.config_version = ?
                  AND v.enabled = 1
                  AND a.enabled = 0""",
            (now_iso, collector_id, int(config_version)),
        )
        restored = max(0, int(getattr(cur, "rowcount", 0) or 0))
        conn.commit()
        return restored
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

def sync_all_monitoring_collectors(user: Any = None) -> dict[str, Any]:
    """Compile and publish latest targets for all enabled collectors.
    
    Extracts live devices and server assets from CMDB, generates updated
    vmagent/snmp_targets, and immediately publishes them to the runtime.
    """
    if not _sync_lock.acquire(blocking=False):
        logger.info("[CollectorAutoSync] Sync already in progress, skipping concurrent run")
        return {"status": "SKIPPED", "reason": "in_progress"}
    try:
        allowed, live_rev, reason = _monitoring_entitlement_allowed()
        if not allowed:
            logger.info("[CollectorAutoSync] Monitoring disabled (%s, rev=%s); revoking stale targets", reason, live_rev)
            return _revoke_active_collector_targets(policy_revision=live_rev, reason=reason)
        from api.monitoring_v1 import _is_primary_local_collector, compile_collector, publish_collector
        conn = get_db_connection()
        try:
            collector_rows = conn.execute(
                """SELECT id, collector_type, enabled FROM monitoring_collectors
                   WHERE enabled = 1 OR (enabled = 0 AND UPPER(collector_type) = 'LOCAL')"""
            ).fetchall()
            collector_ids = [
                str(row["id"])
                for item in collector_rows
                for row in (dict(item) if hasattr(item, "keys") else {"id": item[0], "collector_type": item[1], "enabled": item[2]},)
                if int(row.get("enabled") or 0) == 1 or _is_primary_local_collector(row)
            ]
        finally:
            conn.close()
        if not collector_ids:
            logger.info("[CollectorAutoSync] No enabled collectors found")
            return {"status": "NO_COLLECTORS", "results": []}
        actor = user or {"id": "system-auto-sync", "role": "Administrator", "username": "system"}
        results = []
        for cid in collector_ids:
            allowed, live_rev, reason = _monitoring_entitlement_allowed()
            if not allowed:
                logger.info("[CollectorAutoSync] Monitoring revoked mid-sync (%s, rev=%s); revoking stale targets", reason, live_rev)
                paused = _revoke_active_collector_targets(policy_revision=live_rev, reason=reason)
                paused["results"] = results
                return paused
            try:
                compiled = compile_collector(cid, _user=actor)
                if compiled.get("status") == "UNCHANGED" and compiled.get("already_applied"):
                    published = compiled
                else:
                    published = publish_collector(cid, _user=actor)
                if (
                    compiled.get("status") == "UNCHANGED"
                    and int(compiled.get("assignment_count") or 0) > 0
                    and (published.get("config_version") or compiled.get("config_version"))
                ):
                    restored = _restore_collector_assignments(
                        cid,
                        int(published.get("config_version") or compiled.get("config_version")),
                    )
                    if restored:
                        logger.info("[CollectorAutoSync] Restored %d monitoring assignment(s) for %s v%s", restored, cid, published.get("config_version") or compiled.get("config_version"))
                results.append({
                    "collector_id": cid,
                    "config_version": published.get("config_version"),
                    "status": published.get("status") or "APPLIED",
                    "assignment_count": compiled.get("assignment_count", 0),
                })
                logger.info(
                    "[CollectorAutoSync] Collector %s v%s %s (%s assignments)",
                    cid, published.get("config_version"),
                    "unchanged; runtime verified" if published is compiled and compiled.get("already_applied")
                    else "published",
                    compiled.get("assignment_count", 0),
                )
            except Exception as exc:
                logger.warning(f"[CollectorAutoSync] Failed to sync collector {cid}: {exc}", exc_info=True)
                results.append({  "collector_id": cid,  "status": "FAILED",  "error": str(exc), })
        failed = sum(item["status"] == "FAILED" for item in results)
        status = "FAILED" if failed == len(results) else "PARTIAL_FAILURE" if failed else "SUCCESS"
        return {"status": status, "results": results}
    finally:
        _sync_lock.release()

def _debounced_worker() -> None:
    global _debounce_pending_since
    with _timer_lock:
        _debounce_pending_since = None
    try:
        result = sync_all_monitoring_collectors()
        if result.get("status") == "SKIPPED" and result.get("reason") == "in_progress":
            # Preserve status-triggered updates when a different collector
            # compile/publish is still running as the debounce timer fires.
            trigger_async_monitoring_sync(delay_seconds=5.0)
    except Exception as exc:
        logger.error(f"[CollectorAutoSync] Debounced worker error: {exc}", exc_info=True)

def trigger_async_monitoring_sync(delay_seconds: float = 2.0) -> None:
    """Schedule a debounced asynchronous monitoring targets sync.
    
    Consecutive calls within delay_seconds are merged into a single run.
    Safe to call from HTTP request threads.
    """
    import os
    import sys
    if os.environ.get("ENVIRONMENT") == "test" or "PYTEST_CURRENT_TEST" in os.environ or "pytest" in sys.modules:
        return
    allowed, live_rev, reason = _monitoring_entitlement_allowed()
    if not allowed:
        logger.debug("[CollectorAutoSync] Skipping async sync schedule (%s, rev=%s)", reason, live_rev)
        return
    global _debounce_timer, _debounce_pending_since
    with _timer_lock:
        now = time.monotonic()
        if _debounce_pending_since is None:
            _debounce_pending_since = now
        # Never push the run past the first pending trigger + max wait.
        remaining_budget = max(0.0, _debounce_pending_since + DEBOUNCE_MAX_WAIT_SECONDS - now)
        delay = max(0.0, min(float(delay_seconds), remaining_budget))
        if _debounce_timer is not None:
            _debounce_timer.cancel()
        _debounce_timer = threading.Timer(delay, _debounced_worker)
        _debounce_timer.daemon = True
        _debounce_timer.start()
        logger.debug(f"[CollectorAutoSync] Scheduled debounced sync in {delay:.1f}s")
