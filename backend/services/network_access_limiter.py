"""Shared concurrency gates for outbound network access.

The platform has several collectors which historically maintained their own
thread pools.  This module provides a single process-wide gate for SSH/CLI
work and separate gates for SNMP and reachability probes.  It deliberately
does not contain vendor logic; callers still own connection construction and
timeouts.
"""
from __future__ import annotations
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
import asyncio
from collections import deque
from dataclasses import dataclass
import threading
import time
from typing import Any, Callable, Iterator
from core.config import settings
from services.network_access_lease_service import (
    CMDB_SSH_DEVICE_CAPACITY,
    CMDB_SSH_GLOBAL_CAPACITY,
    CMDB_SSH_PURPOSE,
    NETWORK_SSH_PURPOSE,
    NetworkAccessLeaseError,
    acquire_network_ssh_lease,
)
from services.snmp_observability import SNMP_OBSERVABILITY
_ACTIVE_LOCAL_SNMP_GATES: ContextVar[frozenset[str]] = ContextVar("active_local_snmp_gates", default=frozenset())

class NetworkAccessLimitError(TimeoutError):
    """Raised when a network operation cannot obtain a slot in time."""

def _positive_int(value: Any, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, parsed)

def _device_key(device: Any, username: str | None = None, port: int | None = None) -> str:
    """Return a stable key without ever including a password or secret."""
    if isinstance(device, dict):
        device_id = device.get("id") or device.get("device_id")
        host = device.get("ip_address") or device.get("ip") or device.get("hostname")
        resolved_port = port or device.get("management_port") or device.get("port") or 22
        resolved_user = username or device.get("username") or ""
    else:
        device_id = None
        host = device
        resolved_port = port or 22
        resolved_user = username or ""
    # Device id is preferred so a hostname/IP change does not create a second
    # per-device lane.  The fallback is useful for collectors with partial rows.
    return f"id:{device_id}" if device_id else f"host:{host}:{resolved_port}:{resolved_user}"

def _managed_device_id(device: Any) -> str | None:
    """Return only an explicit canonical DB id; never derive one from a host."""
    if isinstance(device, dict):
        value = device.get("id") or device.get("device_id")
    else:
        value = getattr(device, "id", None) or getattr(device, "device_id", None)
    normalized = str(value).strip() if value is not None else ""
    return normalized or None
_SAFE_OPERATION_LABELS = { "arp",  "cli",  "config_backup",  "inspection",  "ip_locator_command",  "ip_locator_connect",  "mac",  "neighbor",  "route",  "topology",}

def _safe_operation_label(operation: Any) -> str:
    candidate = str(operation or "").strip().lower()
    return candidate if candidate in _SAFE_OPERATION_LABELS else "ssh"
_DEFAULT_LEASE_FACTORY = object()

@dataclass
class _Counters:
    ssh: int = 0
    cmdb_ssh: int = 0
    snmp: int = 0
    probe: int = 0

class _SharedCapacityGate:
    """FIFO process-wide gate usable by synchronous threads and async loops."""
    def __init__(self, capacity: int) -> None:
        self.capacity = _positive_int(capacity, 1)
        self._condition = threading.Condition()
        self._waiters: deque[object] = deque()
        self._active = 0
        self._references = 0
    def acquire(self, timeout: float) -> bool:
        deadline = time.monotonic() + max(0.0, float(timeout))
        ticket = object()
        with self._condition:
            self._waiters.append(ticket)
            self._condition.notify_all()
            while True:
                if self._waiters and self._waiters[0] is ticket and self._active < self.capacity:
                    self._waiters.popleft()
                    self._active += 1
                    self._condition.notify_all()
                    return True
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self._remove_waiter(ticket)
                    return False
                self._condition.wait(remaining)
    async def acquire_async(self, timeout: float) -> bool:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + max(0.0, float(timeout))
        ticket = object()
        with self._condition:
            self._waiters.append(ticket)
            self._condition.notify_all()
        try:
            while True:
                with self._condition:
                    if self._waiters and self._waiters[0] is ticket and self._active < self.capacity:
                        self._waiters.popleft()
                        self._active += 1
                        self._condition.notify_all()
                        return True
                    remaining = deadline - loop.time()
                    if remaining <= 0:
                        self._remove_waiter(ticket)
                        return False
                # Polling is non-blocking; a synchronous release wakes thread
                # waiters and async waiters observe capacity on their next tick.
                await asyncio.sleep(min(0.01, remaining))
        except BaseException:
            self._remove_waiter(ticket)
            raise
    def release(self) -> None:
        with self._condition:
            if self._active <= 0:
                raise ValueError("shared network gate released without an owner")
            self._active -= 1
            self._condition.notify_all()
    def retain(self) -> None:
        with self._condition:
            self._references += 1
    def release_reference(self) -> None:
        with self._condition:
            if self._references <= 0:
                raise ValueError("shared network gate reference released without an owner")
            self._references -= 1
            self._condition.notify_all()
    def _remove_waiter(self, ticket: object) -> None:
        with self._condition:
            try:
                self._waiters.remove(ticket)
            except ValueError:
                return
            self._condition.notify_all()
    @property
    def idle(self) -> bool:
        with self._condition:
            return self._active == 0 and not self._waiters and self._references == 0

def _network_target_key(device: Any, port: int | None = None) -> str:
    """Identify a target independently of credentials, context, or tenant."""
    if isinstance(device, dict):
        device_id = _managed_device_id(device)
        host = device.get("ip_address") or device.get("ip") or device.get("hostname")
        target_port = port or device.get("snmp_port") or 161
    else:
        device_id = _managed_device_id(device)
        host = ( device  if isinstance(device, (str, int))  else getattr(device, "ip_address", None)  or getattr(device, "ip", None)  or getattr(device, "hostname", None))
        target_port = port or getattr(device, "snmp_port", None) or 161
    normalized_host = str(host or "").strip().casefold()
    # Prefer the actual endpoint so two records or credentials for the same
    # physical target cannot create separate per-device lanes.
    if normalized_host:
        return f"host:{normalized_host}:{target_port}"
    if device_id:
        return f"id:{device_id}"
    return f"host:unknown:{target_port}"

def _acquire_gate_chain( gates: list[tuple[_SharedCapacityGate, str]], timeout: float,) -> list[_SharedCapacityGate]:
    deadline = time.monotonic() + max(0.0, float(timeout))
    acquired: list[_SharedCapacityGate] = []
    try:
        for gate, failure_message in gates:
            remaining = max(0.0, deadline - time.monotonic())
            if not gate.acquire(remaining):
                raise NetworkAccessLimitError(failure_message)
            acquired.append(gate)
        return acquired
    except BaseException:
        for gate in reversed(acquired):
            gate.release()
        raise

async def _acquire_gate_chain_async( gates: list[tuple[_SharedCapacityGate, str]], timeout: float,) -> list[_SharedCapacityGate]:
    loop = asyncio.get_running_loop()
    deadline = loop.time() + max(0.0, float(timeout))
    acquired: list[_SharedCapacityGate] = []
    try:
        for gate, failure_message in gates:
            remaining = max(0.0, deadline - loop.time())
            if not await gate.acquire_async(remaining):
                raise NetworkAccessLimitError(failure_message)
            acquired.append(gate)
        return acquired
    except BaseException:
        for gate in reversed(acquired):
            gate.release()
        raise

async def _finish_thread_task(task: asyncio.Task[Any]) -> tuple[Any, bool]:
    """Wait for an offloaded acquire/release even if its caller is cancelled."""
    cancelled = False
    while True:
        try:
            return await asyncio.shield(task), cancelled
        except asyncio.CancelledError:
            cancelled = True
            if task.cancelled():
                raise
            if task.done():
                return task.result(), cancelled

class NetworkAccessLimiter:
    """Process-wide SSH/SNMP/probe concurrency controller.

    Each SSH capacity class has a global semaphore and a per-device lock.
    Existing callers retain the default pool; explicit CMDB sessions use a
    separate bounded pool so they cannot occupy the default pool's slots.
    """
    def __init__(
        self,
        *,
        ssh_global_limit: int | None = None,
        ssh_per_device_limit: int | None = None,
        snmp_global_limit: int | None = None,
        snmp_per_device_limit: int | None = None,
        probe_global_limit: int | None = None,
        probe_per_device_limit: int | None = None,
        acquire_timeout: float | None = None,
        ssh_lease_factory: Callable[..., Any] | None | object = _DEFAULT_LEASE_FACTORY,
    ) -> None:
        self.ssh_global_limit = _positive_int( ssh_global_limit if ssh_global_limit is not None  else getattr(settings, "NETWORK_SSH_GLOBAL_CONCURRENCY", 20),  20,)
        self.ssh_per_device_limit = _positive_int( ssh_per_device_limit if ssh_per_device_limit is not None  else getattr(settings, "NETWORK_SSH_PER_DEVICE_CONCURRENCY", 1),  1,)
        self.snmp_global_limit = _positive_int( snmp_global_limit if snmp_global_limit is not None  else getattr(settings, "NETWORK_SNMP_GLOBAL_CONCURRENCY", 30),  30,)
        self.snmp_per_device_limit = _positive_int(
            snmp_per_device_limit if snmp_per_device_limit is not None
            else getattr(settings, "NETWORK_SNMP_PER_DEVICE_CONCURRENCY", 1),
            1,
        )
        self.probe_global_limit = _positive_int( probe_global_limit if probe_global_limit is not None  else getattr(settings, "NETWORK_PROBE_GLOBAL_CONCURRENCY", 50),  50,)
        self.probe_per_device_limit = _positive_int(
            probe_per_device_limit if probe_per_device_limit is not None
            else getattr(settings, "NETWORK_PROBE_PER_DEVICE_CONCURRENCY", 4),
            4,
        )
        self.acquire_timeout = float( acquire_timeout if acquire_timeout is not None  else getattr(settings, "NETWORK_ACCESS_ACQUIRE_TIMEOUT", 120))
        self._ssh_lease_factory = ( acquire_network_ssh_lease  if ssh_lease_factory is _DEFAULT_LEASE_FACTORY  else ssh_lease_factory)
        self._ssh_global = threading.BoundedSemaphore(self.ssh_global_limit)
        self._cmdb_ssh_global = threading.BoundedSemaphore(CMDB_SSH_GLOBAL_CAPACITY)
        self._snmp_global = _SharedCapacityGate(self.snmp_global_limit)
        self._probe_global = _SharedCapacityGate(self.probe_global_limit)
        self._device_locks: dict[str, threading.BoundedSemaphore] = {}
        self._cmdb_device_locks: dict[str, threading.BoundedSemaphore] = {}
        self._snmp_device_gates: dict[str, _SharedCapacityGate] = {}
        self._probe_device_gates: dict[str, _SharedCapacityGate] = {}
        self._locks_guard = threading.Lock()
        self._counter_guard = threading.Lock()
        self._counters = _Counters()
    def _device_lock(self, key: str, *, capacity_class: str = NETWORK_SSH_PURPOSE) -> threading.BoundedSemaphore:
        with self._locks_guard:
            locks = self._cmdb_device_locks if capacity_class == CMDB_SSH_PURPOSE else self._device_locks
            capacity = CMDB_SSH_DEVICE_CAPACITY if capacity_class == CMDB_SSH_PURPOSE else self.ssh_per_device_limit
            lock = locks.get(key)
            if lock is None:
                lock = threading.BoundedSemaphore(capacity)
                locks[key] = lock
            return lock
    def _network_device_gate( self,  gates: dict[str, _SharedCapacityGate],  device: Any,  port: int | None,  capacity: int,) -> _SharedCapacityGate | None:
        if device is None:
            return None
        key = _network_target_key(device, port)
        with self._locks_guard:
            gate = gates.get(key)
            if gate is not None:
                gate.retain()
                return gate
            gate = _SharedCapacityGate(capacity)
            gate.retain()
            gates[key] = gate
            # Keep target bookkeeping bounded without evicting gates that have
            # an active request or a queued waiter.
            if len(gates) > 4096:
                for stale_key, stale_gate in list(gates.items()):
                    if stale_key != key and stale_gate.idle:
                        gates.pop(stale_key, None)
                        if len(gates) <= 2048:
                            break
            return gate
    @staticmethod
    def _acquire(semaphore: threading.BoundedSemaphore, timeout: float) -> bool:
        return semaphore.acquire(timeout=max(0.0, timeout))
    @contextmanager
    def ssh(
        self,
        device: Any,
        *,
        username: str | None = None,
        port: int | None = None,
        operation: str = "cli",
        timeout: float | None = None,
        coordinated: bool = True,
        capacity_class: str = NETWORK_SSH_PURPOSE,
    ) -> Iterator[None]:
        """Reserve local and, by default, PostgreSQL-shared SSH capacity."""
        if capacity_class not in {NETWORK_SSH_PURPOSE, CMDB_SSH_PURPOSE}:
            raise ValueError("Unknown SSH capacity class")
        cmdb_capacity = capacity_class == CMDB_SSH_PURPOSE
        global_semaphore = self._cmdb_ssh_global if cmdb_capacity else self._ssh_global
        global_capacity = CMDB_SSH_GLOBAL_CAPACITY if cmdb_capacity else self.ssh_global_limit
        device_capacity = CMDB_SSH_DEVICE_CAPACITY if cmdb_capacity else self.ssh_per_device_limit
        counter_name = 'cmdb_ssh' if cmdb_capacity else 'ssh'
        wait_timeout = self.acquire_timeout if timeout is None else timeout
        key = _device_key(device, username=username, port=port)
        device_lock = self._device_lock(key, capacity_class=capacity_class)
        if not self._acquire(device_lock, wait_timeout):
            raise NetworkAccessLimitError( f"device concurrency limit reached for {key} "  f"(operation={_safe_operation_label(operation)})")
        global_acquired = False
        shared_lease = None
        try:
            if not self._acquire(global_semaphore, wait_timeout):
                raise NetworkAccessLimitError( f"global SSH concurrency limit reached ({global_capacity})")
            global_acquired = True
            if coordinated and self._ssh_lease_factory is not None:
                try:
                    lease_options = dict( device_id=_managed_device_id(device),  global_capacity=global_capacity,  device_capacity=device_capacity,  wait_timeout=wait_timeout,)
                    if cmdb_capacity:
                        lease_options['capacity_class'] = CMDB_SSH_PURPOSE
                    shared_lease = self._ssh_lease_factory(**lease_options)
                except NetworkAccessLeaseError as exc:
                    raise NetworkAccessLimitError(str(exc)) from None
            with self._counter_guard:
                setattr(self._counters, counter_name, getattr(self._counters, counter_name) + 1)
            try:
                yield
            finally:
                with self._counter_guard:
                    setattr(self._counters, counter_name, max(0, getattr(self._counters, counter_name) - 1))
        finally:
            try:
                if shared_lease is not None:
                    shared_lease.release()
            finally:
                try:
                    if global_acquired:
                        global_semaphore.release()
                finally:
                    device_lock.release()
    @contextmanager
    def snmp( self,  *,  device: Any = None,  port: int | None = None,  timeout: float | None = None,) -> Iterator[None]:
        target_key = _network_target_key(device, port) if device is not None else "__global__"
        active = _ACTIVE_LOCAL_SNMP_GATES.get()
        if target_key in active:
            SNMP_OBSERVABILITY.record_queue_wait(0.0, "error")
            raise NetworkAccessLimitError("nested_permit")
        wait_timeout = self.acquire_timeout if timeout is None else timeout
        gates: list[tuple[_SharedCapacityGate, str]] = []
        device_gate = self._network_device_gate( self._snmp_device_gates, device, port, self.snmp_per_device_limit,)
        if device_gate is not None:
            gates.append((device_gate, "per-device SNMP concurrency limit reached"))
        gates.append((self._snmp_global, f"global SNMP concurrency limit reached ({self.snmp_global_limit})"))
        queue_started = time.monotonic()
        try:
            acquired = _acquire_gate_chain(gates, wait_timeout)
        except BaseException as exc:
            outcome = ( "timeout" if isinstance(exc, (NetworkAccessLimitError, TimeoutError))  else "cancelled" if isinstance(exc, asyncio.CancelledError)  else "error")
            SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - queue_started, outcome)
            if device_gate is not None:
                device_gate.release_reference()
            raise
        SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - queue_started, "acquired")
        marker = _ACTIVE_LOCAL_SNMP_GATES.set(active | {target_key})
        with self._counter_guard:
            self._counters.snmp += 1
        try:
            yield
        finally:
            _ACTIVE_LOCAL_SNMP_GATES.reset(marker)
            with self._counter_guard:
                self._counters.snmp = max(0, self._counters.snmp - 1)
            for gate in reversed(acquired):
                gate.release()
            if device_gate is not None:
                device_gate.release_reference()
    @contextmanager
    def probe( self,  *,  device: Any = None,  port: int | None = None,  timeout: float | None = None,) -> Iterator[None]:
        wait_timeout = self.acquire_timeout if timeout is None else timeout
        gates: list[tuple[_SharedCapacityGate, str]] = []
        device_gate = self._network_device_gate( self._probe_device_gates, device, port, self.probe_per_device_limit,)
        if device_gate is not None:
            gates.append((device_gate, "per-device probe concurrency limit reached"))
        gates.append((self._probe_global, f"global probe concurrency limit reached ({self.probe_global_limit})"))
        queue_started = time.monotonic()
        try:
            acquired = _acquire_gate_chain(gates, wait_timeout)
        except BaseException as exc:
            outcome = ( "timeout" if isinstance(exc, (NetworkAccessLimitError, TimeoutError))  else "cancelled" if isinstance(exc, asyncio.CancelledError)  else "error")
            SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - queue_started, outcome)
            if device_gate is not None:
                device_gate.release_reference()
            raise
        SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - queue_started, "acquired")
        with self._counter_guard:
            self._counters.probe += 1
        try:
            yield
        finally:
            with self._counter_guard:
                self._counters.probe = max(0, self._counters.probe - 1)
            for gate in reversed(acquired):
                gate.release()
            if device_gate is not None:
                device_gate.release_reference()
    @asynccontextmanager
    async def async_ssh(
        self,
        device: Any,
        *,
        username: str | None = None,
        port: int | None = None,
        operation: str = "cli",
        timeout: float | None = None,
        coordinated: bool = True,
    ) -> Iterator[None]:
        """Async adapter for scrapli/asyncssh collectors."""
        lease = self.ssh( device,  username=username,  port=port,  operation=operation,  timeout=timeout,  coordinated=coordinated,)
        enter_task = asyncio.create_task(asyncio.to_thread(lease.__enter__))
        try:
            await asyncio.shield(enter_task)
        except asyncio.CancelledError:
            try:
                await _finish_thread_task(enter_task)
            except BaseException:
                # A failed enter unwinds its own local permits in ssh().
                pass
            else:
                exit_task = asyncio.create_task( asyncio.to_thread(lease.__exit__, None, None, None))
                try:
                    await _finish_thread_task(exit_task)
                except BaseException:
                    pass
            raise
        try:
            yield
        finally:
            exit_task = asyncio.create_task( asyncio.to_thread(lease.__exit__, None, None, None))
            _, cancelled_during_release = await _finish_thread_task(exit_task)
            if cancelled_during_release:
                raise asyncio.CancelledError
    @asynccontextmanager
    async def async_snmp( self,  *,  device: Any = None,  port: int | None = None,  timeout: float | None = None,) -> Iterator[None]:
        """Async SNMP gate shared across threads and all event loops."""
        wait_timeout = self.acquire_timeout if timeout is None else timeout
        if settings.NETWORK_SNMP_FABRIC:
            from services.snmp_fabric import AdmissionError, shared_permit
            started = time.monotonic()
            admitted = False
            try:
                async with shared_permit(device, port or 161, wait_timeout):
                    admitted = True
                    SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - started, "acquired")
                    with self._counter_guard:
                        self._counters.snmp += 1
                    try:
                        yield
                    finally:
                        with self._counter_guard:
                            self._counters.snmp -= 1
            except BaseException as exc:
                if not admitted:
                    outcome = "cancelled" if isinstance(exc, asyncio.CancelledError) else "error"
                    if isinstance(exc, AdmissionError) and exc.code == "queue_timeout":
                        outcome = "timeout"
                    SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - started, outcome)
                raise
            return
        target_key = _network_target_key(device, port) if device is not None else "__global__"
        active = _ACTIVE_LOCAL_SNMP_GATES.get()
        if target_key in active:
            SNMP_OBSERVABILITY.record_queue_wait(0.0, "error")
            raise NetworkAccessLimitError("nested_permit")
        gates: list[tuple[_SharedCapacityGate, str]] = []
        device_gate = self._network_device_gate( self._snmp_device_gates, device, port, self.snmp_per_device_limit,)
        if device_gate is not None:
            gates.append((device_gate, "per-device SNMP concurrency limit reached"))
        gates.append((self._snmp_global, f"global SNMP concurrency limit reached ({self.snmp_global_limit})"))
        queue_started = time.monotonic()
        try:
            acquired = await _acquire_gate_chain_async(gates, wait_timeout)
        except BaseException as exc:
            outcome = ( "timeout" if isinstance(exc, (NetworkAccessLimitError, TimeoutError))  else "cancelled" if isinstance(exc, asyncio.CancelledError)  else "error")
            SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - queue_started, outcome)
            if device_gate is not None:
                device_gate.release_reference()
            raise
        SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - queue_started, "acquired")
        marker = _ACTIVE_LOCAL_SNMP_GATES.set(active | {target_key})
        with self._counter_guard:
            self._counters.snmp += 1
        try:
            yield
        finally:
            _ACTIVE_LOCAL_SNMP_GATES.reset(marker)
            with self._counter_guard:
                self._counters.snmp = max(0, self._counters.snmp - 1)
            for gate in reversed(acquired):
                gate.release()
            if device_gate is not None:
                device_gate.release_reference()
    @asynccontextmanager
    async def async_probe( self,  *,  device: Any = None,  port: int | None = None,  timeout: float | None = None,) -> Iterator[None]:
        """Async reachability gate shared across threads and all event loops."""
        wait_timeout = self.acquire_timeout if timeout is None else timeout
        gates: list[tuple[_SharedCapacityGate, str]] = []
        device_gate = self._network_device_gate( self._probe_device_gates, device, port, self.probe_per_device_limit,)
        if device_gate is not None:
            gates.append((device_gate, "per-device probe concurrency limit reached"))
        gates.append((self._probe_global, f"global probe concurrency limit reached ({self.probe_global_limit})"))
        queue_started = time.monotonic()
        try:
            acquired = await _acquire_gate_chain_async(gates, wait_timeout)
        except BaseException as exc:
            outcome = ( "timeout" if isinstance(exc, (NetworkAccessLimitError, TimeoutError))  else "cancelled" if isinstance(exc, asyncio.CancelledError)  else "error")
            SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - queue_started, outcome)
            if device_gate is not None:
                device_gate.release_reference()
            raise
        SNMP_OBSERVABILITY.record_queue_wait(time.monotonic() - queue_started, "acquired")
        with self._counter_guard:
            self._counters.probe += 1
        try:
            yield
        finally:
            with self._counter_guard:
                self._counters.probe = max(0, self._counters.probe - 1)
            for gate in reversed(acquired):
                gate.release()
            if device_gate is not None:
                device_gate.release_reference()
    def snapshot(self) -> dict[str, int]:
        with self._counter_guard:
            return {
                "active_ssh": self._counters.ssh,
                "active_cmdb_ssh": self._counters.cmdb_ssh,
                "cmdb_ssh_global_limit": CMDB_SSH_GLOBAL_CAPACITY,
                "cmdb_ssh_per_device_limit": CMDB_SSH_DEVICE_CAPACITY,
                "active_snmp": self._counters.snmp,
                "active_probes": self._counters.probe,
                "ssh_global_limit": self.ssh_global_limit,
                "ssh_per_device_limit": self.ssh_per_device_limit,
                "snmp_global_limit": self.snmp_global_limit,
                "snmp_per_device_limit": self.snmp_per_device_limit,
                "probe_global_limit": self.probe_global_limit,
                "probe_per_device_limit": self.probe_per_device_limit,
            }
_LIMITER = NetworkAccessLimiter()

def get_network_access_limiter() -> NetworkAccessLimiter:
    return _LIMITER

@contextmanager
def limited_connect_handler( device: Any,  connect_handler: Callable[..., Any],  **connection_params: Any,) -> Iterator[Any]:
    """Wrap a Netmiko ``ConnectHandler`` context with the SSH gate."""
    username = connection_params.get("username")
    port = connection_params.get("port")
    with _LIMITER.ssh(device, username=username, port=port):
        with connect_handler(**connection_params) as client:
            yield client
