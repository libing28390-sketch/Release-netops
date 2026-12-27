"""Bounded, exclusive SSH sessions for the four-stage IP locator."""
from __future__ import annotations
from dataclasses import dataclass, field
import hashlib, json, logging, os, socket, threading, time, uuid
from types import SimpleNamespace
from typing import Any, Mapping
from core.config import settings
logger = logging.getLogger(__name__)
_SESSION_DEVICE_KEYS = (
    "id", "hostname", "ip_address", "port", "management_port", "platform", "vendor",
    "platform_profile_id", "platform_code", "parser_platform", "connection_driver",
    "ssh_algorithm_profile", "tenant_id", "site_id", "site", "device_group_id",
)
_TIMEOUT_KEYS = ("timeout", "conn_timeout", "auth_timeout", "banner_timeout", "blocking_timeout", "session_timeout")
_ACTIVE_SESSION = threading.local()

class LocatorSessionError(TimeoutError):
    """A locator SSH session or its distributed lease is unavailable."""

class LocatorSessionLeaseLost(LocatorSessionError):
    """The distributed session lease was lost while a command was running."""

@dataclass
class _SessionEntry:
    device_id: str; connection_key: str; device: dict[str, Any]; client: Any; username: str
    owner_id: str; task_id: str; run_id: str; network_lease: Any; global_lease: dict[str, Any]; last_used: float
    command_lock: threading.Lock = field(default_factory=threading.Lock)
    stop: threading.Event = field(default_factory=threading.Event)
    waiters: int = 0; in_use: bool = False; closing: bool = False
    close_after_use: bool = False; lease_lost: bool = False; disposed: bool = False
    heartbeat_thread: threading.Thread | None = None

def _credential_attempts(device: Mapping[str, Any]) -> list[tuple[str, str]]:
    attempts = [(str(device.get("_ssh_username") or device.get("username") or ""),  str(device.get("_ssh_password") or device.get("password") or ""))]
    for item in device.get("_ssh_fallback_credentials") or []:
        try:
            u, p = item
            attempts.append((str(u or ""), str(p or "")))
        except (TypeError, ValueError):
            continue
    seen, unique = set(), []
    for pair in attempts:
        if all(pair) and pair not in seen:
            seen.add(pair)
            unique.append(pair)
    return unique

def _connection_fingerprint(device: Mapping[str, Any]) -> str:
    mat = {
        "device_id": str(device.get("id") or ""), "host": str(device.get("ip_address") or device.get("hostname") or ""),
        "port": int(device.get("port") or device.get("management_port") or 22),
        "platform": str(device.get("platform") or ""), "connection_driver": str(device.get("connection_driver") or ""),
        "platform_code": str(device.get("platform_code") or ""), "parser_platform": str(device.get("parser_platform") or ""),
        "profile_id": str(device.get("platform_profile_id") or ""), "algorithm_profile": str(device.get("ssh_algorithm_profile") or ""),
        "credentials": _credential_attempts(device), "enable_secret": str(device.get("_ssh_enable") or device.get("enable_password") or ""),
    }
    return hashlib.sha256(json.dumps(mat, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()

def _connection_alive(client: Any) -> bool:
    fn = getattr(client, "is_alive", None)
    if not callable(fn):
        return True
    try:
        return bool(fn())
    except Exception:
        return False

def _close_client(client: Any) -> None:
    try:
        for method in ("disconnect", "close"):
            fn = getattr(client, method, None)
            if callable(fn):
                fn()
                return
    except Exception as exc:
        logger.debug("IP locator SSH session close failed (%s)", type(exc).__name__)

def _release_global_lease(owner_id: str, global_lease: Mapping[str, Any] | None, label: str) -> None:
    if not global_lease:
        return
    try:
        from services import ip_locator_task_service as tasks
        tasks.release_global_access_lease(
            owner_id=owner_id, lease_token=str(global_lease.get("lease_token") or ""),
            slot_id=int(global_lease.get("slot_id") or 0), purpose="ip_locator",
        )
    except Exception as exc:
        logger.warning("[IPLocator] %s (%s)", label, type(exc).__name__)

class ActiveLocatorSession:
    """Safe adapter for one exclusively borrowed locator session."""
    def __init__(self, pool: "IPLocatorSessionPool", entry: _SessionEntry):
        self._pool, self._entry = pool, entry
    @property
    def device_id(self) -> str:
        return self._entry.device_id
    def matches(self, device: Mapping[str, Any]) -> bool:
        return str(device.get("id") or "") == self._entry.device_id and all(
            str(device.get(k) or "") == str(self._entry.device.get(k) or "")
            for k in ("platform_profile_id", "connection_driver", "parser_platform")
        )
    def send_command_text(self, command: str, *, read_timeout: int = 30, cmd_verify: bool = False,  strip_prompt: bool = True, strip_command: bool = True) -> str:
        entry = self._entry
        if entry.lease_lost or entry.closing or entry.disposed:
            raise LocatorSessionLeaseLost("locator SSH session lease is no longer owned")
        rem = self._pool._operation_remaining()
        if rem <= 0:
            raise TimeoutError("locator CLI task deadline exceeded")
        from services.network_access_limiter import get_network_access_limiter
        with get_network_access_limiter().ssh(
            entry.device, username=entry.username,
            port=int(entry.device.get("port") or entry.device.get("management_port") or 22),
            operation="ip_locator_command", timeout=max(0.1, rem), coordinated=False,
        ):
            if entry.lease_lost or entry.closing or not entry.network_lease.is_valid:
                raise LocatorSessionLeaseLost("locator SSH session lease is no longer owned")
            rem = self._pool._operation_remaining()
            if rem <= 0:
                raise LocatorSessionError("locator CLI command budget exhausted")
            try:
                out = entry.client.send_command(
                    command, cmd_verify=cmd_verify, strip_prompt=strip_prompt,
                    strip_command=strip_command, read_timeout=min(float(read_timeout), rem),
                )
            except Exception:
                if not _connection_alive(entry.client):
                    self._pool._mark_for_close(entry)
                raise
        if self._pool._operation_remaining() <= 0:
            self._pool._mark_for_close(entry)
            raise LocatorSessionError("locator CLI command exceeded deadline")
        return str(out or "")
    def send_command(self, command: str) -> SimpleNamespace:
        try:
            return SimpleNamespace(success=True, output=self.send_command_text(command), command=command, error="")
        except Exception as exc:
            return SimpleNamespace(success=False, output="", command=command, error=f"CLI_QUERY_FAILED:{type(exc).__name__}")
    def legacy_client(self) -> "_LegacySessionClient":
        return _LegacySessionClient(self)

class _LegacySessionClient:
    def __init__(self, session: ActiveLocatorSession):
        self._session = session
    def send_command(self, command: str, **kw: Any) -> str:
        return self._session.send_command_text(
            command, read_timeout=int(kw.get("read_timeout") or 30), cmd_verify=bool(kw.get("cmd_verify", False)),
            strip_prompt=bool(kw.get("strip_prompt", True)), strip_command=bool(kw.get("strip_command", True)),
        )

class IPLocatorSessionPool:
    """Per-process exclusive pool backed by cross-process PostgreSQL leases."""
    def __init__(self, *, idle_seconds: int | None = None, heartbeat_interval: float | None = None):
        self.idle_seconds = max(1, int(idle_seconds if idle_seconds is not None else getattr(settings, "IP_LOCATOR_CLI_IDLE_SECONDS", 15)))
        self.heartbeat_interval = max(0.5, float(heartbeat_interval if heartbeat_interval is not None else min(5, self.idle_seconds / 3)))
        self._lock, self._entries, self._opening_locks, self._operation_deadline = threading.RLock(), {}, {}, threading.local()
    def _operation_remaining(self) -> float:
        dl = float(getattr(self._operation_deadline, "value", 0.0) or 0.0)
        return max(0.0, dl - time.monotonic()) if dl else float("inf")
    @staticmethod
    def _worker_owner() -> str:
        return f"ip-locator-session:{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:8]}"
    def _is_idle_expired(self, entry: _SessionEntry, now: float) -> bool:
        return not entry.in_use and entry.waiters == 0 and (now - entry.last_used) >= self.idle_seconds
    def _connect(self, device: dict[str, Any], timeout: float) -> tuple[Any, str]:
        from netmiko import NetmikoAuthenticationException
        from core.platform_utils import normalize_device_platform
        from services import ip_locator_service as legacy
        from services.network_access_limiter import get_network_access_limiter
        raw_plat, vendor = str(device.get("platform") or "").strip().lower(), str(device.get("vendor") or "").strip()
        if not raw_plat and not vendor:
            raise LocatorSessionError("device vendor/platform is missing")
        platform = str(normalize_device_platform(vendor, raw_plat) or "").strip().lower()
        exp_type = legacy.PLATFORM_DEVICE_TYPE_MAP.get(platform)
        drv = str(device.get("connection_driver") or "").strip().lower()
        cfg_type = (drv if drv in set(legacy.PLATFORM_DEVICE_TYPE_MAP.values()) else legacy.PLATFORM_DEVICE_TYPE_MAP.get(drv)) if drv else None
        if not exp_type or (drv and not cfg_type):
            raise LocatorSessionError(f"no registered SSH driver for platform {platform or '<empty>'}")
        if cfg_type and cfg_type != exp_type:
            raise LocatorSessionError("device platform and connection driver do not match")
        attempts = _credential_attempts(device)
        if not attempts:
            raise PermissionError("No usable SSH credentials are configured for this device")
        last_auth, deadline = None, time.monotonic() + max(0.0, timeout)
        for username, password in attempts:
            attempt = {**device, "platform": platform, "_ssh_username": username, "_ssh_password": password}
            params, rem, client = legacy._build_ssh_params(attempt), deadline - time.monotonic(), None
            if rem <= 0:
                raise LocatorSessionError("locator SSH connect deadline exceeded")
            try:
                with get_network_access_limiter().ssh(attempt, username=username, port=int(params.get("port") or 22),
                                                      operation="ip_locator_connect", timeout=rem, coordinated=False):
                    rem = deadline - time.monotonic()
                    if rem <= 0:
                        raise LocatorSessionError("locator SSH connect budget exhausted")
                    for key in _TIMEOUT_KEYS:
                        params[key] = min(float(params.get(key) or rem), rem)
                    client = legacy.ConnectHandler(**params)
                if time.monotonic() >= deadline:
                    raise LocatorSessionError("locator SSH connection exceeded deadline")
                if params.get("secret"):
                    try:
                        client.enable()
                    except Exception:
                        pass
                if time.monotonic() >= deadline:
                    raise LocatorSessionError("locator SSH enable exceeded deadline")
                return client, username
            except NetmikoAuthenticationException as exc:
                last_auth = exc
                _close_client(client)
            except Exception:
                _close_client(client)
                raise
        if last_auth is not None:
            raise last_auth
        raise PermissionError("No usable SSH credentials are configured for this device")
    def _open_entry(self, device: dict[str, Any], *, task_id: str, run_id: str, deadline: float) -> _SessionEntry:
        dev_id = str(device.get("id") or "").strip()
        if not dev_id:
            raise LocatorSessionError("managed device identity is required for locator CLI")
        owner, lease_sec, net_lease, glob_lease = self._worker_owner(), 90, None, None
        try:
            from services import ip_locator_task_service as tasks
            from services.network_access_lease_service import acquire_network_ssh_lease
        except Exception as exc:
            raise LocatorSessionError("locator CLI budget service is unavailable") from exc
        while time.monotonic() < deadline:
            try:
                net_lease = acquire_network_ssh_lease(
                    device_id=dev_id,
                    global_capacity=max(1, int(getattr(settings, "NETWORK_SSH_GLOBAL_CONCURRENCY", 20))),
                    device_capacity=max(1, int(getattr(settings, "NETWORK_SSH_PER_DEVICE_CONCURRENCY", 1))),
                    wait_timeout=max(0.1, deadline - time.monotonic()), lease_seconds=lease_sec, heartbeat_seconds=self.heartbeat_interval,
                )
            except Exception as exc:
                raise LocatorSessionError("shared network SSH budget is unavailable") from exc
            try:
                glob_lease = tasks.acquire_global_access_lease(
                    owner_id=owner, run_id=run_id or task_id,
                    capacity=max(1, int(getattr(settings, "IP_LOCATOR_CLI_GLOBAL_CONCURRENCY", 5))),
                    purpose="ip_locator", lease_seconds=lease_sec,
                )
            except Exception:
                net_lease.release()
                raise
            if glob_lease is not None:
                break
            net_lease.release()
            net_lease = None
            time.sleep(min(0.2, max(0.01, deadline - time.monotonic())))
        else:
            raise LocatorSessionError("locator CLI device/global concurrency budget is busy")
        try:
            client, username = self._connect(device, max(0.1, deadline - time.monotonic()))
            sess_dev = {k: device.get(k) for k in _SESSION_DEVICE_KEYS if device.get(k) is not None}
            sess_dev["username"] = username
            return _SessionEntry(
                device_id=dev_id, connection_key=_connection_fingerprint(device), device=sess_dev, client=client,
                username=username, owner_id=owner, task_id=task_id, run_id=run_id, network_lease=net_lease,
                global_lease=glob_lease, last_used=time.monotonic(), waiters=1,
            )
        except Exception:
            _release_global_lease(owner, glob_lease, "Locator slot release failed")
            if net_lease is not None:
                net_lease.release()
            raise
    def _entry_heartbeat(self, entry: _SessionEntry) -> None:
        while not entry.stop.wait(self.heartbeat_interval):
            now = time.monotonic()
            with self._lock:
                if entry.disposed:
                    return
                idle_exp = self._is_idle_expired(entry, now)
            if idle_exp:
                self._dispose_entry(entry)
                return
            try:
                from services import ip_locator_task_service as tasks
                ok = tasks.renew_global_access_lease(
                    owner_id=entry.owner_id, lease_token=str(entry.global_lease.get("lease_token") or ""),
                    slot_id=int(entry.global_lease.get("slot_id") or 0), purpose="ip_locator", lease_seconds=90,
                ) and bool(entry.network_lease.is_valid)
            except Exception as exc:
                logger.warning("[IPLocator] SSH session lease renewal failed (%s)", type(exc).__name__)
                ok = False
            if not ok:
                with self._lock:
                    entry.lease_lost = entry.close_after_use = True
                    busy = entry.in_use or entry.waiters > 0
                if not busy:
                    self._dispose_entry(entry)
                    return
    def _get_or_open_entry(self, device: dict[str, Any], *, task_id: str, run_id: str, deadline: float) -> _SessionEntry:
        dev_id = str(device.get("id") or "").strip()
        if not dev_id:
            raise LocatorSessionError("managed device identity is required for locator CLI")
        key = _connection_fingerprint(device)
        with self._lock:
            opening_lock = self._opening_locks.setdefault(dev_id, threading.Lock())
        if not opening_lock.acquire(timeout=max(0.1, deadline - time.monotonic())):
            raise LocatorSessionError("timed out waiting for local device session initialization")
        try:
            while time.monotonic() < deadline:
                candidate: _SessionEntry | None = None
                candidate_client: Any = None
                ex: _SessionEntry | None = None
                replaceable = False
                with self._lock:
                    ex = self._entries.get(dev_id)
                    if ex and ex.connection_key == key and not ex.closing and not ex.lease_lost and not self._is_idle_expired(ex, time.monotonic()):
                        ex.waiters += 1
                        candidate = ex
                        candidate_client = ex.client
                    elif ex:
                        ex.close_after_use = True
                        replaceable = bool(not ex.in_use and ex.waiters == 0)
                if candidate is not None:
                    alive = _connection_alive(candidate_client)
                    with self._lock:
                        if alive and not candidate.closing and not candidate.lease_lost and not candidate.disposed:
                            candidate.last_used = time.monotonic()
                            return candidate
                        candidate.waiters -= 1
                        candidate.close_after_use = True
                        replaceable = bool(not candidate.in_use and candidate.waiters == 0)
                    if replaceable:
                        self._dispose_entry(candidate)
                        continue
                    time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))
                    continue
                if ex and replaceable:
                    self._dispose_entry(ex)
                    continue
                if ex:
                    time.sleep(min(0.1, max(0.01, deadline - time.monotonic())))
                    continue
                entry = self._open_entry(device, task_id=task_id, run_id=run_id, deadline=deadline)
                with self._lock:
                    if dev_id in self._entries:
                        entry.close_after_use = True
                    else:
                        self._entries[dev_id] = entry
                        entry.heartbeat_thread = threading.Thread(target=self._entry_heartbeat, args=(entry,), name=f"ip-locator-session-{dev_id[:24]}", daemon=True)
                        entry.heartbeat_thread.start()
                        return entry
                self._dispose_entry(entry)
            raise LocatorSessionError("timed out waiting for a reusable locator SSH session")
        finally:
            opening_lock.release()
    def _dispose_entry(self, entry: _SessionEntry) -> bool:
        with self._lock:
            if entry.disposed:
                return True
            if entry.in_use or entry.waiters > 0:
                entry.close_after_use = True
                return False
            entry.closing = entry.disposed = True
            if self._entries.get(entry.device_id) is entry:
                self._entries.pop(entry.device_id, None)
            entry.stop.set()
        _close_client(entry.client)
        try:
            _release_global_lease(entry.owner_id, entry.global_lease, "SSH session lease release failed")
        finally:
            entry.network_lease.release()
        return True
    def _mark_for_close(self, entry: _SessionEntry) -> None:
        with self._lock:
            entry.close_after_use = True
            busy = entry.in_use or entry.waiters > 0
        if not busy:
            self._dispose_entry(entry)
    def run(self, device: dict[str, Any], callback: Any, *, task_id: str, run_id: str, wait_seconds: int) -> Any:
        deadline = time.monotonic() + max(1, int(wait_seconds))
        while time.monotonic() < deadline:
            entry = self._get_or_open_entry(device, task_id=task_id, run_id=run_id, deadline=deadline)
            acquired = entry.command_lock.acquire(timeout=max(0.1, deadline - time.monotonic()))
            with self._lock:
                entry.waiters = max(0, entry.waiters - 1)
                use = bool(acquired and not entry.closing and not entry.lease_lost and not entry.disposed)
                if use:
                    entry.in_use, entry.last_used = True, time.monotonic()
            if not acquired:
                if entry.close_after_use:
                    self._mark_for_close(entry)
                raise LocatorSessionError("timed out waiting for exclusive locator SSH session")
            if not use:
                entry.command_lock.release()
                self._mark_for_close(entry)
                continue
            prev_sess, prev_dl = getattr(_ACTIVE_SESSION, "entry", None), getattr(self._operation_deadline, "value", None)
            _ACTIVE_SESSION.entry, self._operation_deadline.value = (self, entry), deadline
            try:
                res = callback()
                if entry.lease_lost:
                    raise LocatorSessionLeaseLost("locator SSH session lease was lost during the command")
                if time.monotonic() >= deadline:
                    entry.close_after_use = True
                    raise LocatorSessionError("locator CLI callback exceeded deadline")
                return res
            except Exception:
                if not _connection_alive(entry.client):
                    entry.close_after_use = True
                raise
            finally:
                _ACTIVE_SESSION.entry = prev_sess
                if prev_dl is None:
                    try:
                        del self._operation_deadline.value
                    except AttributeError:
                        pass
                else:
                    self._operation_deadline.value = prev_dl
                with self._lock:
                    entry.in_use, entry.last_used = False, time.monotonic()
                    dispose = entry.close_after_use or entry.lease_lost
                entry.command_lock.release()
                if dispose:
                    self._dispose_entry(entry)
        raise LocatorSessionError("locator CLI task deadline exceeded")
    def close_all(self) -> None:
        with self._lock:
            entries = list(self._entries.values())
        for e in entries:
            self._mark_for_close(e)
    def snapshot(self) -> dict[str, int]:
        with self._lock:
            entries = list(self._entries.values())
            return {"active_sessions": len(entries), "active_commands": sum(1 for e in entries if e.in_use),
                    "idle_timeout_seconds": self.idle_seconds,
                    "max_sessions": max(1, int(getattr(settings, "IP_LOCATOR_CLI_GLOBAL_CONCURRENCY", 5)))}
_SESSION_POOL: IPLocatorSessionPool | None = None
_SESSION_POOL_LOCK = threading.Lock()

def get_ip_locator_session_pool() -> IPLocatorSessionPool:
    global _SESSION_POOL
    if _SESSION_POOL is None:
        with _SESSION_POOL_LOCK:
            if _SESSION_POOL is None:
                _SESSION_POOL = IPLocatorSessionPool()
    return _SESSION_POOL

def close_ip_locator_sessions() -> None:
    if _SESSION_POOL is not None:
        _SESSION_POOL.close_all()

def get_active_locator_session(device: Mapping[str, Any]) -> ActiveLocatorSession | None:
    active = getattr(_ACTIVE_SESSION, "entry", None)
    if not isinstance(active, tuple) or len(active) != 2:
        return None
    pool, entry = active
    return ActiveLocatorSession(pool, entry) if (entry is not None and str(device.get("id") or "") == entry.device_id) else None
__all__ = [
    "ActiveLocatorSession", "IPLocatorSessionPool", "LocatorSessionError", "LocatorSessionLeaseLost",
    "close_ip_locator_sessions", "get_active_locator_session", "get_ip_locator_session_pool",
]
