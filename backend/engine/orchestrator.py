import time
import uuid
import logging
from concurrent.futures import ThreadPoolExecutor
from typing import List, Dict, Any, Optional
from .registry import DriverRegistry
from .base import ExecutionMode, ExecutionResult
logger = logging.getLogger("engine.orchestrator")

_PILOT_NO_DEVICE_IO_MODULES = frozenset({"cmdb", "dcim"})
_TELEMETRY_ALL_MODULES: tuple[str, ...] = ("monitoring", "topology", "enterprise")
_MONITORING_MODULES: tuple[str, ...] = ("monitoring",)
_PROTOCOL_MODULES: tuple[str, ...] = ("monitoring", "topology")
_TELEMETRY_CONTROL_MODULES: tuple[str, ...] = ("monitoring", "enterprise")


def _check_telemetry_entitlement(
    required_modules: tuple[str, ...] = _TELEMETRY_ALL_MODULES,
) -> tuple[bool, str, int]:
    """Fail-closed entitlement check using live DB policy_revision."""
    from core.license import get_license_status, get_live_policy_revision
    try:
        live_rev = int(get_live_policy_revision())
    except Exception:
        return False, "policy_state_unavailable", -1
    try:
        status = get_license_status(force_refresh=False)
        if int(getattr(status, "policy_revision", 0) or 0) != live_rev:
            status = get_license_status(force_refresh=True)
    except Exception:
        return False, "license_status_unavailable", live_rev

    eff_state = str(getattr(status, "effective_state", "") or "")
    resolver = getattr(status, "_resolved_effective_state", None)
    if callable(resolver):
        eff_state = str(resolver() or eff_state)
    if not bool(getattr(status, "valid", False)) or eff_state in {"minimal_recovery", "expired_readonly"}:
        reason = eff_state if eff_state in {"minimal_recovery", "expired_readonly"} else (
            str(getattr(status, "error_code", "") or "") or "license_invalid"
        )
        return False, reason, live_rev

    matched = [m for m in required_modules if status.has_module(m)]
    if not matched:
        return False, f"missing_module:{','.join(required_modules)}", live_rev
    if not any(m not in _PILOT_NO_DEVICE_IO_MODULES for m in matched):
        return False, "device_io_disallowed_for_modules", live_rev
    return True, "", live_rev

class ExecutionOrchestrator:
    """
    并发执行编排器 (Execution-as-a-Service 核心)
    """
    _instance = None
    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            cls._instance = super().__new__(cls)
        return cls._instance
    def __init__(self, max_workers: int = 50):
        if hasattr(self, 'initialized'): return
        self.executor = ThreadPoolExecutor(max_workers=max_workers, thread_name_prefix="netops-exec")
        self.initialized = True
    def execute_single(self, device: Dict[str, Any], mode: str, content: Any,   task_id: str = None, **kwargs) -> Dict[str, Any]:
        """单点执行封装"""
        start_time = time.perf_counter()
        task_id = task_id or f"task-{uuid.uuid4().hex[:8]}"
        try:
            platform = str(device.get("platform") or "").lower()
            category = str(device.get("device_category") or "").lower()
            asset_type = device.get("asset_type")
            if not asset_type:
                if any(t in platform for t in ("ubuntu", "linux", "centos", "debian", "redhat", "server")) or "server" in category:
                    asset_type = "server"
                else:
                    asset_type = "network"
            driver = DriverRegistry.get_driver(asset_type, device)
            # 执行
            from services.network_access_limiter import get_network_access_limiter
            limiter = get_network_access_limiter()
            with limiter.ssh(device, operation=f"automation:{mode}"):
                res = driver.execute(ExecutionMode(mode.lower()), content, **kwargs)
            # 注入审计字段
            res["task_id"] = task_id
            res["mode"] = mode
            if "device" not in res:
                res["device"] = device.get("ip_address") or device.get("ip")
            duration = time.perf_counter() - start_time
            if "duration" not in res:
                res["duration"] = duration
            try:
                from core.metrics import metrics_registry
                metrics_registry.record_ssh(duration, res.get("success", False))
            except Exception:
                pass
            return res
        except Exception as e:
            duration = time.perf_counter() - start_time
            try:
                from core.metrics import metrics_registry
                metrics_registry.record_ssh(duration, False)
            except Exception:
                pass
            return { "success": False, "stderr": str(e), "device": device.get("ip_address"),  "task_id": task_id, "mode": mode, "duration": duration}
    def batch_execute(self, devices: List[Dict[str, Any]], mode: str, content: Any,   **kwargs) -> List[Dict[str, Any]]:
        """批量并发执行模型"""
        batch_id = f"batch-{uuid.uuid4().hex[:8]}"
        def _exec_task(d):
            return self.execute_single(d, mode, content, task_id=batch_id, **kwargs)
        results = list(self.executor.map(_exec_task, devices))
        return results

def get_orchestrator() -> ExecutionOrchestrator:
    return ExecutionOrchestrator()

def _mark_background_db_context() -> None:
    """Route this task's DB connections through the background budget (review #32)."""
    try:
        from database.core import mark_background_db_context
        mark_background_db_context()
    except Exception:
        pass

async def _run_device_round(devices, concurrency, collect):
    """Consume the round lazily, with at most one active job per worker."""
    import asyncio
    pending = iter(devices)
    async def worker():
        for device in pending:
            await collect(device)
    async with asyncio.TaskGroup() as group:
        for _ in range(min(concurrency, len(devices))):
            group.create_task(worker())

def _task_is_active(task) -> bool:
    if task is None or task.done():
        return False
    cancelling = getattr(task, "cancelling", None)
    if callable(cancelling):
        try:
            if cancelling() > 0:
                return False
        except Exception:
            pass
    return True


def _cancel_task_threadsafe(task) -> None:
    if task is None or task.done():
        return
    get_loop = getattr(task, "get_loop", None)
    if callable(get_loop):
        try:
            loop = get_loop()
            if loop is not None and loop.is_running():
                import asyncio
                try:
                    running_loop = asyncio.get_running_loop()
                except RuntimeError:
                    running_loop = None
                if running_loop is not loop:
                    loop.call_soon_threadsafe(task.cancel)
                    return
        except RuntimeError:
            pass
    task.cancel()


class TelemetryOrchestrator:
    """
    A/B Dual Loops Telemetry Scheduler
    """
    _instance = None
    OFFLINE_FAST_PROBE_BASE_SECONDS = 60
    OFFLINE_FAST_PROBE_MAX_SECONDS = 300
    # Review #5: one process at a time runs the collection loops.
    LOOPS_LEASE_NAME = "telemetry_orchestrator_loops"
    @staticmethod
    def _clock() -> float:
        return time.monotonic()
    def __new__(cls, *args, **kwargs):
        if not cls._instance:
            cls._instance = super().__new__(cls)
        return cls._instance
    def __init__(self):
        if hasattr(self, 'initialized'): return
        self.a_loop_task = None
        self.b_loop_task = None
        self.protocol_loop_task = None
        self.snmp_hardware_loop_task = None
        self.snmp_hardware_discovery_loop_task = None
        self.telemetry_control_loop_task = None
        self.fabric_task = None
        self.leader_task = None
        self._loops_lease = None
        self._offline_fast_probe_next_at = {}
        self._offline_fast_probe_failures = {}
        self._paused_loop_logs: dict[str, tuple[str, int]] = {}
        self.initialized = True
    def _ensure_loop_entitled(self, loop_name: str, required_modules: tuple[str, ...]) -> bool:
        allowed, reason, rev = _check_telemetry_entitlement(required_modules)
        if allowed:
            self._paused_loop_logs.pop(loop_name, None)
            return True
        log_key = (reason, rev)
        if self._paused_loop_logs.get(loop_name) != log_key:
            self._paused_loop_logs[loop_name] = log_key
            logger.warning(
                "[Orchestrator] Paused %s (reason=%s, policy_revision=%s)",
                loop_name,
                reason,
                rev,
            )
        return False
    def is_running(self) -> bool:
        for name in (
            "leader_task", "fabric_task", "a_loop_task", "b_loop_task", "protocol_loop_task",
            "snmp_hardware_loop_task", "snmp_hardware_discovery_loop_task", "telemetry_control_loop_task",
        ):
            if _task_is_active(getattr(self, name, None)):
                return True
        return False
    def cancel_active_tasks(self) -> None:
        for name in (
            "leader_task", "fabric_task", "a_loop_task", "b_loop_task", "protocol_loop_task",
            "snmp_hardware_loop_task", "snmp_hardware_discovery_loop_task", "telemetry_control_loop_task",
        ):
            _cancel_task_threadsafe(getattr(self, name, None))
    async def _fabric_loop_guarded(self):
        import asyncio
        if not await asyncio.to_thread(self._ensure_loop_entitled, "fabric_task", _PROTOCOL_MODULES):
            return
        from services.snmp_fabric_scheduler import run_scheduler
        await run_scheduler()
    def _should_probe_fast_device(self, device, *, now_monotonic=None) -> bool:
        device_id = str(device.get("id") or "")
        status = str(device.get("status") or "").strip().lower()
        if not device_id:
            return True
        if status != "offline":
            self._offline_fast_probe_next_at.pop(device_id, None)
            self._offline_fast_probe_failures.pop(device_id, None)
            return True
        next_probe_at = self._offline_fast_probe_next_at.get(device_id)
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        return next_probe_at is None or now >= next_probe_at
    def _record_fast_probe_completed(self, device_id, *, reachable, now_monotonic=None) -> None:
        normalized_id = str(device_id or "")
        if not normalized_id:
            return
        if reachable:
            self._offline_fast_probe_next_at.pop(normalized_id, None)
            self._offline_fast_probe_failures.pop(normalized_id, None)
            return
        failures = self._offline_fast_probe_failures.get(normalized_id, 0) + 1
        self._offline_fast_probe_failures[normalized_id] = failures
        delay = self.OFFLINE_FAST_PROBE_BASE_SECONDS
        for _ in range(failures - 1):
            if delay >= self.OFFLINE_FAST_PROBE_MAX_SECONDS:
                break
            delay = min(delay * 2, self.OFFLINE_FAST_PROBE_MAX_SECONDS)
        now = time.monotonic() if now_monotonic is None else float(now_monotonic)
        self._offline_fast_probe_next_at[normalized_id] = now + delay
    async def a_loop(self):
        """A-Loop: 高频任务 (15s) - 设备可达性探活（TCP/ICMP + SNMP sysUpTime）。

        不采集接口：接口状态与流量只来自 snmp_exporter 链路（review #18）。
        """
        from services.snmp_fabric_scheduler import legacy_filter, legacy_slot
        from services.background_monitor_service import process_device_fast, _as_dict, _db_quick
        import asyncio
        import sys
        _mark_background_db_context()
        logger.info("[Orchestrator] Starting A-Loop (High-Frequency)")
        monitor_concurrency = 20 if sys.platform != 'win32' else 2
        while True:
            if not await asyncio.to_thread(self._ensure_loop_entitled, "a_loop", _MONITORING_MODULES):
                return
            try:
                # Always query through the configured PostgreSQL adapter.
                devices = await asyncio.to_thread(
                    _db_quick,
                    "SELECT * FROM devices WHERE ip_address IS NOT NULL AND ip_address != ''" + legacy_filter("reachability", "devices"),
                    fetchall=True,
                )
                devices = [_as_dict(device) for device in devices]
                current_device_ids = {str(device.get("id") or "") for device in devices}
                self._offline_fast_probe_next_at = {
                    device_id: next_probe_at
                    for device_id, next_probe_at in self._offline_fast_probe_next_at.items()
                    if device_id in current_device_ids
                }
                self._offline_fast_probe_failures = { device_id: failures  for device_id, failures in self._offline_fast_probe_failures.items()  if device_id in current_device_ids}
                async def bounded_fast(d):
                    device_id = str(d.get("id") or "")
                    try:
                        if not self._should_probe_fast_device(d):
                            return
                        if not await asyncio.to_thread(self._ensure_loop_entitled, "a_loop", _MONITORING_MODULES):
                            return
                        async with legacy_slot(d, "reachability") as allowed:
                            if not allowed:
                                return
                            reachable = await process_device_fast(d)
                        # Review #13: None means an internal error, not a probe result.
                        if reachable is not None:
                            self._record_fast_probe_completed(device_id, reachable=bool(reachable))
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        # Review #3: one device must never abort the round.
                        logger.warning("[Orchestrator A-Loop] Device %s probe failed (%s)", device_id, type(exc).__name__)
                await _run_device_round(devices, monitor_concurrency, bounded_fast)
            except Exception as e:
                logger.error(f"[Orchestrator A-Loop] Error: {e}")
            await asyncio.sleep(15)
    async def b_loop(self):
        """B-Loop: 中低频任务 (60s+) - CPU/内存/硬件环境/接口全量性能数据"""
        from services.snmp_fabric_scheduler import legacy_filter, legacy_slot
        from services.background_monitor_service import ( process_device_slow,  _run_monitoring_sync_work,  _run_telemetry_maintenance,  sync_lldp_neighbor_alerts,  _db_quick,)
        import asyncio
        import sys
        _mark_background_db_context()
        logger.info("[Orchestrator] Starting B-Loop (Low-Frequency)")
        monitor_concurrency = 20 if sys.platform != 'win32' else 2
        maintenance_counter = 0
        # Cycle 0 performs the initial metadata/protocol pass. Later cycles
        # honor the role profile instead of forcing CLI collection every minute.
        slow_cycle_tick = 0
        while True:
            if not await asyncio.to_thread(self._ensure_loop_entitled, "b_loop", _MONITORING_MODULES):
                return
            try:
                # As in the A-Loop, PostgreSQL is authoritative.
                devices = await asyncio.to_thread( _db_quick,  "SELECT * FROM devices WHERE status = 'online'" + legacy_filter("monitoring", "devices"),  fetchall=True,)
                current_slow_cycle = slow_cycle_tick
                slow_cycle_tick += 1
                async def bounded_slow(d):
                    try:
                        if not await asyncio.to_thread(self._ensure_loop_entitled, "b_loop", _MONITORING_MODULES):
                            return
                        async with legacy_slot(d, "monitoring") as allowed:
                            if not allowed:
                                return
                            await process_device_slow(d, cycle_tick=current_slow_cycle)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        # Review #3: keep LLDP sync and SSH pool cleanup running.
                        device_id = d.get("id") if isinstance(d, dict) else "unknown"
                        logger.warning("[Orchestrator B-Loop] Device %s collection failed (%s)", device_id, type(exc).__name__)
                await _run_device_round(devices, monitor_concurrency, bounded_slow)
                maintenance_counter += 1
                if maintenance_counter >= 12: # Run ~every 12 mins
                    maintenance_counter = 0
                    await asyncio.to_thread(_run_telemetry_maintenance)
                    # Reclaim idle SSH sessions independently of collector
                    # success so a failed device cannot leak a login session.
                    from engine.pool import ConnectionPool
                    ConnectionPool().cleanup()
                await _run_monitoring_sync_work(sync_lldp_neighbor_alerts)
            except Exception as e:
                logger.error(f"[Orchestrator B-Loop] Error: {e}")
            await asyncio.sleep(60)
    async def protocol_loop(self):
        """Protocol-Loop: 高频轻量协议状态巡检 (30s) - BFD / BGP / OSPF SNMP 邻居与会话告警"""
        from services.snmp_fabric_scheduler import legacy_filter, legacy_slot
        from services.background_monitor_service import process_device_protocol, _db_quick
        import asyncio
        import os
        import sys
        _mark_background_db_context()
        interval_sec = max(10, int(os.environ.get("PROTOCOL_POLL_INTERVAL_SECONDS", "30") or 30))
        logger.info("[Orchestrator] Starting Protocol-Loop (BFD/BGP/OSPF every %ss)", interval_sec)
        monitor_concurrency = 20 if sys.platform != 'win32' else 2
        while True:
            if not await asyncio.to_thread(self._ensure_loop_entitled, "protocol_loop", _PROTOCOL_MODULES):
                return
            try:
                devices = await asyncio.to_thread(
                    _db_quick,
                    "SELECT * FROM devices WHERE status = 'online'" + legacy_filter("protocol", "devices"),
                    fetchall=True,
                )
                async def bounded_protocol(d):
                    try:
                        if not await asyncio.to_thread(self._ensure_loop_entitled, "protocol_loop", _PROTOCOL_MODULES):
                            return
                        async with legacy_slot(d, "protocol") as allowed:
                            if not allowed:
                                return
                            await process_device_protocol(d)
                    except asyncio.CancelledError:
                        raise
                    except Exception as exc:
                        device_id = d.get("id") if isinstance(d, dict) else "unknown"
                        logger.warning("[Orchestrator Protocol-Loop] Device %s collection failed (%s)", device_id, type(exc).__name__)
                await _run_device_round(devices, monitor_concurrency, bounded_protocol)
            except asyncio.CancelledError:
                raise
            except Exception as e:
                logger.error(f"[Orchestrator Protocol-Loop] Error: {e}")
            await asyncio.sleep(interval_sec)
    async def snmp_hardware_loop(self):
        """Sample discovered OIDs without waiting for full discovery walks."""
        await self._run_snmp_hardware_loop(discovery_only=False)
    async def snmp_hardware_discovery_loop(self):
        """Refresh rule-derived inventory independently of frequent samples."""
        await self._run_snmp_hardware_loop(discovery_only=True)
    async def _run_snmp_hardware_loop(self, *, discovery_only: bool):
        import asyncio
        _mark_background_db_context()
        operation = "discovery" if discovery_only else "sampling"
        logger.info("[Orchestrator] Starting LibreNMS-rule SNMP %s loop", operation)
        import os as _os
        base_concurrency = 2
        if not discovery_only:
            # Review #14: configurable sampling concurrency (default 8, was 4).
            try:
                base_concurrency = max(1, int(_os.environ.get("SNMP_HARDWARE_SAMPLING_CONCURRENCY", "8")))
            except (TypeError, ValueError):
                base_concurrency = 8
        upgrade_concurrency = base_concurrency
        if discovery_only:
            import os
            try:
                # Review #7: rediscover faster while devices still run on a
                # previous collection version.
                upgrade_concurrency = max( base_concurrency,  int(os.environ.get("SNMP_HARDWARE_DISCOVERY_UPGRADE_CONCURRENCY", "4")),)
            except (TypeError, ValueError):
                upgrade_concurrency = 4
        tick_seconds = 60 if discovery_only else 10
        loop = asyncio.get_running_loop()
        # Review #14: per-device tasks outlive a tick. A slow device keeps its
        # own task running while every other device is still scheduled on the
        # next tick, instead of the whole round waiting for the slowest one.
        inflight: dict[str, asyncio.Task] = {}
        from collections import OrderedDict
        pending = OrderedDict()
        try:
            while True:
                loop_label = "snmp_hardware_discovery_loop" if discovery_only else "snmp_hardware_loop"
                if not await asyncio.to_thread(self._ensure_loop_entitled, loop_label, _MONITORING_MODULES):
                    return
                cycle_started = loop.time()
                try:
                    from services.background_monitor_service import _db_quick
                    from services.snmp_hardware_poller_service import DISCOVERY_VERSION, collect_device_hardware, hardware_due_filter_sql
                    from services.snmp_fabric_scheduler import legacy_filter, legacy_slot
                    upgrade_column = ""
                    if discovery_only:
                        version_literal = str(DISCOVERY_VERSION).replace("'", "''")
                        upgrade_column = (
                            ", NOT EXISTS (SELECT 1 FROM snmp_hardware_capabilities AS cap "
                            f"WHERE cap.device_id = d.id AND cap.discovery_version = '{version_literal}') "
                            "AS discovery_upgrade_pending"
                        )
                    devices = await asyncio.to_thread(
                        _db_quick,
                        f"""
                        SELECT d.*, COALESCE(pa.asset_type, '') AS asset_type{upgrade_column}
                          FROM devices AS d
                          LEFT JOIN physical_assets AS pa ON pa.id = d.asset_id
                         WHERE d.status = 'online'
                           AND d.ip_address IS NOT NULL AND d.ip_address <> ''
                           {"" if discovery_only else hardware_due_filter_sql()}
                           {legacy_filter("discovery" if discovery_only else "hardware")}
                         ORDER BY d.id
                        """,
                        fetchall=True,
                    )
                    def _upgrade_flag(device) -> bool:
                        # Rows may be dicts or psycopg2 DictRow objects.
                        try:
                            return bool(device["discovery_upgrade_pending"])
                        except (KeyError, IndexError, TypeError):
                            return False
                    upgrade_pending = discovery_only and any(_upgrade_flag(device) for device in devices or [])
                    async def collect_one(device):
                        try:
                            if not await asyncio.to_thread(self._ensure_loop_entitled, loop_label, _MONITORING_MODULES):
                                return {"status": "paused"}
                            async with legacy_slot(device, "discovery" if discovery_only else "hardware") as allowed:
                                if not allowed:
                                    return {"status": "skipped"}
                                return await collect_device_hardware( device, discovery_only=discovery_only, poll_only=not discovery_only,)
                        except asyncio.CancelledError:
                            raise
                        except Exception as exc:
                            device_id = device.get("id") if isinstance(device, dict) else "unknown"
                            logger.warning( "LibreNMS-rule SNMP %s failed for device %s (%s)",  operation,  device_id,  type(exc).__name__,)
                            return {"status": "failed"}
                    if discovery_only:
                        limit = upgrade_concurrency if upgrade_pending else base_concurrency
                        await _run_device_round(devices or [], limit, collect_one)
                    else:
                        # Carry waiting positions across ticks, but refresh the device
                        # row and discard devices that are no longer eligible.
                        current = {str(row["id"]): row for row in devices or []}
                        for key in pending.keys() - current.keys():
                            del pending[key]
                        for key, task in list(inflight.items()):
                            if task.done():
                                del inflight[key]
                        for key in current:
                            if key not in inflight:
                                pending[key] = None
                        end = cycle_started + tick_seconds
                        while pending or inflight:
                            remaining = end - loop.time()
                            if remaining <= 0:
                                break
                            while pending and len(inflight) < base_concurrency:
                                key, _ = pending.popitem(last=False)
                                inflight[key] = asyncio.create_task(collect_one(current[key]))
                            done, _ = await asyncio.wait( inflight.values(), timeout=remaining, return_when=asyncio.FIRST_COMPLETED,)
                            if not done:
                                break
                            for key, task in list(inflight.items()):
                                if task in done:
                                    del inflight[key]
                except Exception as exc:
                    logger.warning("LibreNMS-rule SNMP %s cycle failed: %s", operation, type(exc).__name__)
                await asyncio.sleep(max(0.1, tick_seconds - (loop.time() - cycle_started)))
        finally:
            # Cancellation can also arrive during the sleep between ticks.
            for task in inflight.values():
                task.cancel()
            if inflight:
                await asyncio.gather(*inflight.values(), return_exceptions=True)
    @staticmethod
    def _loops_lease_required() -> bool:
        import os
        value = os.environ.get("TELEMETRY_LOOPS_REQUIRE_LEASE", "1").strip().lower()
        return value not in ("0", "false", "no", "off")
    @staticmethod
    def _loops_lease_seconds() -> int:
        import os
        try:
            value = int(os.environ.get("TELEMETRY_LOOPS_LEASE_SECONDS", "90"))
        except (TypeError, ValueError):
            value = 90
        return max(15, value)
    def start_loops(self):
        """Start the collection loops once a cross-process lease is held (review #5).

        Every process with RUN_SCHEDULER=1 calls this. Only the lease holder
        runs the loops; the others stay on standby and take over when the
        holder's lease expires. TELEMETRY_LOOPS_REQUIRE_LEASE=0 restores the
        old unconditional start (single-process development only).
        """
        import asyncio
        if not self._ensure_loop_entitled("start_loops", _TELEMETRY_ALL_MODULES):
            return
        if not self._loops_lease_required():
            self._start_worker_loops()
            return
        if self.leader_task is None or self.leader_task.done():
            self.leader_task = asyncio.create_task(self._leader_loop())
    async def _leader_loop(self):
        import asyncio
        from core.scheduler_lock import _acquire_scheduler_lock_async, _release_scheduler_lock_async, collection_lease
        lease_seconds = self._loops_lease_seconds()
        renew_every = max(5.0, lease_seconds / 3.0)
        # Stop our loops a little before the lease can expire so a successor
        # never overlaps with us.
        safety_margin = min(10.0, lease_seconds / 6.0)
        standby_logged = False
        while True:
            if not await asyncio.to_thread(self._ensure_loop_entitled, "start_loops", _TELEMETRY_ALL_MODULES):
                return
            lease = None
            try:
                lease = await _acquire_scheduler_lock_async(self.LOOPS_LEASE_NAME, lease_seconds)
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("[Orchestrator] Collection loop lease acquire failed (%s)", type(exc).__name__)
            if lease is None:
                if not standby_logged:
                    logger.warning(
                        "[Orchestrator] Collection loops are running in another process (lease %s); "
                        "this process stays on standby. Check RUN_SCHEDULER/WORKERS if this is unexpected.",
                        self.LOOPS_LEASE_NAME,
                    )
                    standby_logged = True
                await asyncio.sleep(renew_every)
                continue
            standby_logged = False
            self._loops_lease = lease
            last_renewed = self._clock()
            logger.info("[Orchestrator] Acquired collection loop lease; starting loops")
            token = collection_lease.set(lease)
            try:
                self._start_worker_loops()
                while True:
                    if not await asyncio.to_thread(self._ensure_loop_entitled, "start_loops", _TELEMETRY_ALL_MODULES):
                        logger.warning("[Orchestrator] License downgraded; stopping collection loops")
                        return
                    deadline = last_renewed + lease_seconds - safety_margin
                    await asyncio.sleep(min(renew_every, max(0, deadline - self._clock())))
                    started = self._clock()
                    if started >= deadline:
                        break
                    try:
                        async with asyncio.timeout(deadline - started):
                            renewed = await asyncio.to_thread(lease.heartbeat)
                    except Exception as exc:
                        logger.warning("[Orchestrator] Renewal failed (%s)", type(exc).__name__)
                        renewed = False
                    if not renewed:
                        logger.error("[Orchestrator] Renewal unconfirmed, stopping collection")
                        break
                    last_renewed = started
            finally:
                collection_lease.reset(token)
                lease.revoke()
                await self._stop_worker_loops()
                self._loops_lease = None
                await _release_scheduler_lock_async(lease)
    def _start_worker_loops(self):
        import asyncio
        from core.config import settings
        if settings.NETWORK_SNMP_FABRIC and (not self.fabric_task or self.fabric_task.done()):
            if self._ensure_loop_entitled("fabric_task", _PROTOCOL_MODULES):
                self.fabric_task = asyncio.create_task(self._fabric_loop_guarded())
        if (not self.a_loop_task or self.a_loop_task.done()) and self._ensure_loop_entitled("a_loop", _MONITORING_MODULES):
            self.a_loop_task = asyncio.create_task(self.a_loop())
        if (not self.b_loop_task or self.b_loop_task.done()) and self._ensure_loop_entitled("b_loop", _MONITORING_MODULES):
            self.b_loop_task = asyncio.create_task(self.b_loop())
        if (not self.protocol_loop_task or self.protocol_loop_task.done()) and self._ensure_loop_entitled("protocol_loop", _PROTOCOL_MODULES):
            self.protocol_loop_task = asyncio.create_task(self.protocol_loop())
        if (not self.snmp_hardware_loop_task or self.snmp_hardware_loop_task.done()) and self._ensure_loop_entitled("snmp_hardware_loop", _MONITORING_MODULES):
            self.snmp_hardware_loop_task = asyncio.create_task(self.snmp_hardware_loop())
        if (not self.snmp_hardware_discovery_loop_task or self.snmp_hardware_discovery_loop_task.done()) and self._ensure_loop_entitled("snmp_hardware_discovery_loop", _MONITORING_MODULES):
            self.snmp_hardware_discovery_loop_task = asyncio.create_task(self.snmp_hardware_discovery_loop())
        if (not self.telemetry_control_loop_task or self.telemetry_control_loop_task.done()) and self._ensure_loop_entitled("telemetry_control_loop", _TELEMETRY_CONTROL_MODULES):
            self.telemetry_control_loop_task = asyncio.create_task(self.telemetry_control_loop())
    async def _stop_worker_loops(self):
        import asyncio
        workers = {
            name: getattr(self, name) for name in (
                "fabric_task", "a_loop_task", "b_loop_task", "protocol_loop_task",
                "snmp_hardware_loop_task", "snmp_hardware_discovery_loop_task", "telemetry_control_loop_task",
            ) if getattr(self, name) is not None
        }
        for task in workers.values():
            task.cancel()
        results = await asyncio.gather(*workers.values(), return_exceptions=True)
        for name, result in zip(workers, results):
            if isinstance(result, Exception):
                logger.error("Collection worker %s stopped with %s", name, type(result).__name__)
            if getattr(self, name) is workers[name]:
                setattr(self, name, None)
    async def stop_loops_and_wait(self):
        import asyncio
        from core.scheduler_lock import _release_scheduler_lock_async
        leader = self.leader_task
        if leader is not None:
            leader.cancel()
            await asyncio.gather(leader, return_exceptions=True)
            if self.leader_task is leader:
                self.leader_task = None
        await self._stop_worker_loops()
        if self._loops_lease is not None:
            lease, self._loops_lease = self._loops_lease, None
            await _release_scheduler_lock_async(lease)
    def stop_loops(self):
        """Compatibility entry point for synchronous callers."""
        import asyncio
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.stop_loops_and_wait())
        return loop.create_task(self.stop_loops_and_wait())
    async def _run_telemetry_control_cycle(self) -> Dict[str, Any]:
        """Run one Telemetry job-recovery and alert-evaluation pass off the event loop."""
        import asyncio
        from services.telemetry_alert_service import evaluate_telemetry_alerts
        from services.telemetry_config_service import recover_pending_publish_jobs
        recovery_result: Dict[str, Any] = {"checked": 0, "recovered": 0, "failed": 0}
        alert_result: Dict[str, Any] = {"vm_available": False, "evaluated": 0, "alerts_active": 0, "alerts_resolved": 0}
        try:
            recovery_result = await asyncio.to_thread(recover_pending_publish_jobs)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("[Orchestrator Telemetry] Pending publish job recovery failed: %s", type(exc).__name__)
        try:
            alert_result = await asyncio.to_thread(evaluate_telemetry_alerts)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.warning("[Orchestrator Telemetry] Alert evaluation failed: %s", type(exc).__name__)
        return {"recovery": recovery_result, "alerts": alert_result}
    async def telemetry_control_loop(self):
        """Recover stranded Telemetry publish jobs on boot and evaluate Telemetry alerts periodically."""
        import asyncio
        _mark_background_db_context()
        logger.info("[Orchestrator] Starting Telemetry control loop (job recovery + alert evaluation)")
        while True:
            if not await asyncio.to_thread(self._ensure_loop_entitled, "telemetry_control_loop", _TELEMETRY_CONTROL_MODULES):
                return
            try:
                await self._run_telemetry_control_cycle()
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                logger.warning("[Orchestrator Telemetry] Control cycle failed: %s", type(exc).__name__)
            await asyncio.sleep(60)

def get_telemetry_orchestrator() -> TelemetryOrchestrator:
    return TelemetryOrchestrator()
