"""Owner-fenced PostgreSQL leases for synchronized scheduler jobs."""
from __future__ import annotations
import asyncio
import functools
from contextvars import ContextVar
import logging
import threading
import time
import uuid
from typing import Any
from database import get_db_connection
logger = logging.getLogger(__name__)
SLOW_SYNCHRONIZED_JOB_WARNING_SECONDS = 1.0

def _log_slow_synchronized_job(
    lock_name: str,
    *,
    started_at: float,
    acquired_at: float,
    work_started_at: float | None,
    work_finished_at: float | None,
    finished_at: float,
) -> None:
    total_seconds = max(0.0, finished_at - started_at)
    if total_seconds < SLOW_SYNCHRONIZED_JOB_WARNING_SECONDS:
        return
    work_seconds = ( max(0.0, work_finished_at - work_started_at)  if work_started_at is not None and work_finished_at is not None  else 0.0)
    cleanup_started_at = work_finished_at if work_finished_at is not None else acquired_at
    logger.warning(
        "Slow synchronized scheduler job %s total=%.3fs lock_wait=%.3fs work=%.3fs cleanup=%.3fs",
        lock_name,
        total_seconds,
        max(0.0, acquired_at - started_at),
        work_seconds,
        max(0.0, finished_at - cleanup_started_at),
    )

class SchedulerLockLease:
    """A renewable database lease which releases only its own owner token."""
    def __init__(self, lock_name: str, owner_token: str, expire_seconds: int):
        self.lock_name = lock_name
        self.owner_token = owner_token
        self.expire_seconds = max(1, int(expire_seconds))
        self._heartbeat_interval = max(0.25, min(30.0, self.expire_seconds / 3.0))
        self._heartbeat_stop = threading.Event()
        self._lost = threading.Event()
        self._heartbeat_thread: threading.Thread | None = None
        self._state_lock = threading.Lock()
        self._released = False
    def heartbeat(self) -> bool:
        with self._state_lock:
            if self._released:
                return False
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.execute(
                """
                UPDATE scheduler_locks
                   SET expires_at = clock_timestamp() + (? * INTERVAL '1 second')
                 WHERE lock_name = ?
                   AND owner_token = ?
                   AND expires_at > clock_timestamp()
                RETURNING lock_name
                """,
                (self.expire_seconds, self.lock_name, self.owner_token),
            )
            renewed = cursor.fetchone() is not None
            conn.commit()
            return renewed
        except Exception as exc:
            try:
                if conn is not None:
                    conn.rollback()
            except Exception:
                pass
            logger.warning( "Scheduler lease heartbeat failed for %s (%s)",  self.lock_name,  type(exc).__name__,)
            return False
        finally:
            if conn is not None:
                conn.close()
    def revoke(self) -> None:
        """Locally fence writes before stopping workers or handing off ownership."""
        self._lost.set()
    def require_active(self, conn=None) -> None:
        """Stop on renewal loss; pin ownership to a writer transaction if supplied."""
        if self._lost.is_set() or self._heartbeat_stop.is_set():
            raise RuntimeError("Scheduler lease is no longer active")
        if conn is not None:
            owner = conn.execute(
                """SELECT 1 FROM scheduler_locks
                    WHERE lock_name = ? AND owner_token = ? AND expires_at > clock_timestamp()
                    FOR SHARE""",
                (self.lock_name, self.owner_token),
            ).fetchone()
            if not owner or self._lost.is_set():
                self._lost.set()
                raise RuntimeError("Scheduler lease ownership lost")
    def _heartbeat_loop(self) -> None:
        while not self._heartbeat_stop.wait(self._heartbeat_interval):
            if not self.heartbeat():
                self._lost.set()
                if not self._heartbeat_stop.is_set():
                    logger.warning("Scheduler lease ownership lost for %s", self.lock_name)
                return
    def __enter__(self) -> "SchedulerLockLease":
        with self._state_lock:
            if self._released:
                raise RuntimeError("Cannot enter a released scheduler lease")
            if self._heartbeat_thread is None:
                self._heartbeat_thread = threading.Thread( target=self._heartbeat_loop,  name=f"scheduler-lease-{self.lock_name[:32]}",  daemon=True,)
                self._heartbeat_thread.start()
        return self
    def release(self) -> bool:
        with self._state_lock:
            if self._released:
                return False
            self._released = True
        self._heartbeat_stop.set()
        heartbeat_thread = self._heartbeat_thread
        if heartbeat_thread is not None and heartbeat_thread is not threading.current_thread():
            heartbeat_thread.join(timeout=max(1.0, self._heartbeat_interval + 1.0))
        conn = None
        try:
            conn = get_db_connection()
            cursor = conn.execute(
                """
                DELETE FROM scheduler_locks
                 WHERE lock_name = ? AND owner_token = ?
                RETURNING lock_name
                """,
                (self.lock_name, self.owner_token),
            )
            released = cursor.fetchone() is not None
            conn.commit()
            return released
        except Exception as exc:
            try:
                if conn is not None:
                    conn.rollback()
            except Exception:
                pass
            logger.warning( "Scheduler lease release failed for %s (%s)",  self.lock_name,  type(exc).__name__,)
            return False
        finally:
            if conn is not None:
                conn.close()
    def __exit__(self, _exc_type, _exc_value, _traceback) -> None:
        self.release()
collection_lease: ContextVar[SchedulerLockLease | None] = ContextVar("collection_lease", default=None)
collection_attempt = ContextVar("collection_attempt", default=None)

def check_collection_owner(conn=None) -> None:
    lease = collection_lease.get()
    if lease is not None:
        lease.require_active(conn)
    attempt = collection_attempt.get()
    if attempt is not None:
        if attempt.get("revoked") or time.monotonic() >= attempt["deadline"]:
            from services.snmp_fabric import AdmissionError
            raise AdmissionError("plan_stale")
        if conn is not None:
            from services.snmp_fabric import require_attempt
            require_attempt(conn)

async def run_collection_sync(function, *args, **kwargs):
    """Keep the worker alive until a blocking call has actually returned."""
    check_collection_owner()
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        try:
            await _finish_lease_operation(task)
        except Exception as exc:
            logger.warning("Collection cleanup failed (%s)", type(exc).__name__)
        raise

def acquire_scheduler_lock( lock_name: str,  expire_seconds: int = 60,) -> SchedulerLockLease | None:
    """Atomically acquire a lease, returning ``None`` when another owner holds it.

    PostgreSQL's conflict-update predicate handles concurrent claim attempts
    without raising/logging a duplicate-key error. Expired rows are cleaned
    opportunistically; the upsert remains the authoritative atomic claim.
    """
    lease_seconds = max(1, int(expire_seconds))
    owner_token = uuid.uuid4().hex
    conn = None
    try:
        conn = get_db_connection()
        conn.execute("DELETE FROM scheduler_locks WHERE expires_at <= clock_timestamp()")
        cursor = conn.execute(
            """
            INSERT INTO scheduler_locks (lock_name, owner_token, locked_at, expires_at)
            VALUES (
                ?, ?, clock_timestamp(),
                clock_timestamp() + (? * INTERVAL '1 second')
            )
            ON CONFLICT (lock_name) DO UPDATE
               SET owner_token = EXCLUDED.owner_token,
                   locked_at = EXCLUDED.locked_at,
                   expires_at = EXCLUDED.expires_at
             WHERE scheduler_locks.expires_at <= EXCLUDED.locked_at
            RETURNING owner_token
            """,
            (lock_name, owner_token, lease_seconds),
        )
        row = cursor.fetchone()
        conn.commit()
        if row is None:
            return None
        return SchedulerLockLease(lock_name, owner_token, lease_seconds)
    except Exception as exc:
        try:
            if conn is not None:
                conn.rollback()
        except Exception:
            pass
        logger.debug( "Scheduler lease acquire failed for %s (%s)",  lock_name,  type(exc).__name__,)
        return None
    finally:
        if conn is not None:
            conn.close()

def synchronized_scheduler_job(lock_name: str, expire_seconds: int = 55, *, pass_lease: bool = False):
    """Ensure only one instance runs; renew while active and release on exit."""
    def decorator(func):
        if asyncio.iscoroutinefunction(func):
            @functools.wraps(func)
            async def async_wrapper(*args: Any, **kwargs: Any):
                started_at = time.perf_counter()
                acquired_at = started_at
                work_started_at = None
                work_finished_at = None
                lease = await _acquire_scheduler_lock_async(lock_name, expire_seconds)
                acquired_at = time.perf_counter()
                if lease is None:
                    logger.debug("Scheduler lock %s is already held. Skipping execution.", lock_name)
                    _log_slow_synchronized_job(
                        lock_name,
                        started_at=started_at,
                        acquired_at=acquired_at,
                        work_started_at=None,
                        work_finished_at=None,
                        finished_at=time.perf_counter(),
                    )
                    return None
                try:
                    # Starting the heartbeat does not perform database I/O.
                    lease.__enter__()
                    work_started_at = time.perf_counter()
                    try:
                        if pass_lease:
                            kwargs["scheduler_lease"] = lease
                        return await func(*args, **kwargs)
                    finally:
                        work_finished_at = time.perf_counter()
                except Exception as exc:
                    logger.error( "Error executing synchronized scheduler job %s: %s",  lock_name,  type(exc).__name__,  exc_info=True,)
                    return None
                finally:
                    try:
                        await _release_scheduler_lock_async(lease)
                    finally:
                        _log_slow_synchronized_job(
                            lock_name,
                            started_at=started_at,
                            acquired_at=acquired_at,
                            work_started_at=work_started_at,
                            work_finished_at=work_finished_at,
                            finished_at=time.perf_counter(),
                        )
            return async_wrapper
        @functools.wraps(func)
        def sync_wrapper(*args: Any, **kwargs: Any):
            started_at = time.perf_counter()
            acquired_at = started_at
            work_started_at = None
            work_finished_at = None
            lease = acquire_scheduler_lock(lock_name, expire_seconds)
            acquired_at = time.perf_counter()
            if lease is None:
                logger.debug("Scheduler lock %s is already held. Skipping execution.", lock_name)
                _log_slow_synchronized_job(
                    lock_name,
                    started_at=started_at,
                    acquired_at=acquired_at,
                    work_started_at=None,
                    work_finished_at=None,
                    finished_at=time.perf_counter(),
                )
                return None
            try:
                with lease:
                    work_started_at = time.perf_counter()
                    try:
                        if pass_lease:
                            kwargs["scheduler_lease"] = lease
                        return func(*args, **kwargs)
                    finally:
                        work_finished_at = time.perf_counter()
            except Exception as exc:
                logger.error( "Error executing synchronized scheduler job %s: %s",  lock_name,  type(exc).__name__,  exc_info=True,)
                return None
            finally:
                _log_slow_synchronized_job(
                    lock_name,
                    started_at=started_at,
                    acquired_at=acquired_at,
                    work_started_at=work_started_at,
                    work_finished_at=work_finished_at,
                    finished_at=time.perf_counter(),
                )
        return sync_wrapper
    return decorator

async def _finish_lease_operation(task: asyncio.Task):
    """Finish lease cleanup even if the caller is cancelled again.

    Cancelling a coroutine cannot stop an in-flight synchronous DB operation.
    Its result must be consumed so a successfully acquired lease is released.
    """
    while True:
        try:
            return await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done():
                return task.result()

async def _acquire_scheduler_lock_async( lock_name: str, expire_seconds: int,) -> SchedulerLockLease | None:
    task = asyncio.create_task( asyncio.to_thread(acquire_scheduler_lock, lock_name, expire_seconds))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        lease = await _finish_lease_operation(task)
        if lease is not None:
            await _finish_lease_operation( asyncio.create_task(asyncio.to_thread(lease.release)))
        raise

async def _release_scheduler_lock_async(lease: SchedulerLockLease) -> None:
    task = asyncio.create_task(asyncio.to_thread(lease.release))
    try:
        await asyncio.shield(task)
    except asyncio.CancelledError:
        await _finish_lease_operation(task)
        raise
