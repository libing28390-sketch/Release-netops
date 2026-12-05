import asyncio
import threading
import time
from contextlib import ExitStack
from concurrent.futures import ThreadPoolExecutor

import pytest

from services.network_access_limiter import (
    NetworkAccessLimitError,
    NetworkAccessLimiter,
)
from services.network_access_lease_service import NetworkAccessLeaseError
from services.background_monitor_service import _device_poll_profile, _should_collect


def test_per_device_lane_serializes_operations():
    limiter = NetworkAccessLimiter(
        ssh_global_limit=2,
        ssh_per_device_limit=1,
        acquire_timeout=2,
        ssh_lease_factory=None,
    )
    active = 0
    max_active = 0
    guard = threading.Lock()

    def work():
        nonlocal active, max_active
        with limiter.ssh({"id": "device-1", "ip_address": "10.0.0.1"}):
            with guard:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.03)
            with guard:
                active -= 1

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(work) for _ in range(2)]
        for future in futures:
            future.result(timeout=2)
    assert max_active == 1


def test_global_limit_applies_across_devices():
    limiter = NetworkAccessLimiter(
        ssh_global_limit=1,
        ssh_per_device_limit=1,
        acquire_timeout=2,
        ssh_lease_factory=None,
    )
    active = 0
    max_active = 0
    guard = threading.Lock()

    def work(device_id):
        nonlocal active, max_active
        with limiter.ssh({"id": device_id, "ip_address": device_id}):
            with guard:
                active += 1
                max_active = max(max_active, active)
            time.sleep(0.03)
            with guard:
                active -= 1

    with ThreadPoolExecutor(max_workers=2) as pool:
        list(pool.map(work, ("device-1", "device-2")))
    assert max_active == 1
    assert limiter.snapshot()["active_ssh"] == 0


def test_shared_lease_error_fails_closed_and_releases_process_guards():
    def unavailable_lease(**_kwargs):
        raise NetworkAccessLeaseError("shared SSH lease coordination is unavailable; access denied")

    limiter = NetworkAccessLimiter(
        ssh_global_limit=1,
        ssh_per_device_limit=1,
        acquire_timeout=0.1,
        ssh_lease_factory=unavailable_lease,
    )

    with pytest.raises(NetworkAccessLimitError, match="shared SSH lease coordination"):
        with limiter.ssh({"id": "device-1"}):
            pytest.fail("network work must not run without a shared lease")

    assert limiter.snapshot()["active_ssh"] == 0
    # A caller that owns a long-lived shared lease may bypass the nested claim.
    with limiter.ssh({"id": "device-1"}, coordinated=False):
        pass


def test_unknown_operation_label_is_not_echoed_in_errors():
    limiter = NetworkAccessLimiter(
        ssh_global_limit=1,
        ssh_per_device_limit=1,
        acquire_timeout=0.01,
        ssh_lease_factory=None,
    )
    with limiter.ssh({"id": "device-1"}):
        with pytest.raises(NetworkAccessLimitError) as error:
            with limiter.ssh(
                {"id": "device-1"},
                operation="user-provided-sensitive-label",
                timeout=0.01,
            ):
                pass
    assert "user-provided-sensitive-label" not in str(error.value)
    assert "operation=ssh" in str(error.value)


def test_cmdb_and_default_capacity_are_independent_for_the_same_device():
    limiter = NetworkAccessLimiter(
        ssh_global_limit=1, ssh_per_device_limit=1,
        acquire_timeout=0, ssh_lease_factory=None,
    )
    with limiter.ssh({"id": "device-1"}):
        with limiter.ssh({"id": "device-1"}, capacity_class="cmdb_cli"):
            assert limiter.snapshot()["active_ssh"] == 1
            assert limiter.snapshot()["active_cmdb_ssh"] == 1
            with pytest.raises(NetworkAccessLimitError):
                with limiter.ssh({"id": "device-1"}, capacity_class="cmdb_cli"):
                    pytest.fail("Duplicate CMDB session must be rejected")
    assert limiter.snapshot()["active_ssh"] == 0
    assert limiter.snapshot()["active_cmdb_ssh"] == 0


def test_cmdb_global_capacity_is_three_and_does_not_block_default_pool():
    limiter = NetworkAccessLimiter(acquire_timeout=0, ssh_lease_factory=None)
    with ExitStack() as stack:
        for device in range(3):
            stack.enter_context(limiter.ssh({"id": f"device-{device}"}, capacity_class="cmdb_cli"))
        with pytest.raises(NetworkAccessLimitError, match="global SSH"):
            with limiter.ssh({"id": "device-extra"}, capacity_class="cmdb_cli"):
                pytest.fail("CMDB capacity must not exceed three")
        with limiter.ssh({"id": "device-0"}):
            assert limiter.snapshot()["active_cmdb_ssh"] == 3
            assert limiter.snapshot()["active_ssh"] == 1
    assert limiter.snapshot()["active_cmdb_ssh"] == 0


def test_cmdb_shared_lease_failure_releases_local_capacity():
    def unavailable_lease(**kwargs):
        assert kwargs["capacity_class"] == "cmdb_cli"
        assert kwargs["global_capacity"] == 3
        assert kwargs["device_capacity"] == 1
        raise NetworkAccessLeaseError("simulated CMDB coordination failure")

    limiter = NetworkAccessLimiter(acquire_timeout=0, ssh_lease_factory=unavailable_lease)
    with pytest.raises(NetworkAccessLimitError, match="simulated CMDB"):
        with limiter.ssh({"id": "device-1"}, capacity_class="cmdb_cli"):
            pytest.fail("SSH cannot run without its shared lease")
    with limiter.ssh({"id": "device-1"}, capacity_class="cmdb_cli", coordinated=False):
        assert limiter.snapshot()["active_cmdb_ssh"] == 1
    assert limiter.snapshot()["active_cmdb_ssh"] == 0


def test_role_poll_profile_keeps_snmp_interface_frequent_and_cli_periodic():
    core = _device_poll_profile({"role": "core"})
    access = _device_poll_profile({"role": "access"})
    assert core["interface"] == 1
    assert core["info"] == 10
    assert core["protocol"] == 2
    assert access["protocol"] == 10
    assert _should_collect(1, core["interface"])
    assert not _should_collect(1, core["info"])
    assert _should_collect(10, core["info"])
    assert not _should_collect(1, access["protocol"])


@pytest.mark.parametrize("kind", ["snmp", "probe"])
def test_async_and_sync_gates_share_one_process_capacity_across_loops(kind):
    limiter = NetworkAccessLimiter(
        snmp_global_limit=1,
        probe_global_limit=1,
        acquire_timeout=5,
        ssh_lease_factory=None,
    )
    sync_gate = getattr(limiter, kind)
    async_gate = getattr(limiter, f"async_{kind}")
    start = threading.Barrier(3)
    guard = threading.Lock()
    active = 0
    peak = 0

    def enter():
        nonlocal active, peak
        with guard:
            active += 1
            peak = max(peak, active)

    def leave():
        nonlocal active
        with guard:
            active -= 1

    def run_loop():
        async def exercise():
            await asyncio.to_thread(start.wait)

            async def request():
                async with async_gate():
                    enter()
                    try:
                        await asyncio.sleep(0.02)
                    finally:
                        leave()

            await asyncio.gather(*(request() for _ in range(30)))

        asyncio.run(exercise())

    def run_sync():
        start.wait()
        with sync_gate():
            enter()
            try:
                time.sleep(0.05)
            finally:
                leave()

    with ThreadPoolExecutor(max_workers=3) as pool:
        futures = [pool.submit(run_loop), pool.submit(run_loop), pool.submit(run_sync)]
        for future in futures:
            future.result(timeout=5)

    assert peak <= 1


def test_async_snmp_per_device_gate_unifies_contexts_and_credentials():
    limiter = NetworkAccessLimiter(
        snmp_global_limit=4,
        snmp_per_device_limit=1,
        acquire_timeout=1,
        ssh_lease_factory=None,
    )
    guard = threading.Lock()
    active = 0
    peak = 0

    async def request(context_name: str, community: str) -> None:
        nonlocal active, peak
        device = {
            "ip_address": "192.0.2.90",
            "port": 161,
            "context_name": context_name,
            "community": community,
        }
        async with limiter.async_snmp(device=device, port=161):
            with guard:
                active += 1
                peak = max(peak, active)
            try:
                await asyncio.sleep(0.03)
            finally:
                with guard:
                    active -= 1

    async def exercise() -> None:
        await asyncio.gather(
            request("Blue", "community-a"),
            request("Red", "community-b"),
        )

    asyncio.run(exercise())

    assert peak == 1
    assert limiter.snapshot()["active_snmp"] == 0


def test_async_probe_per_device_gate_unifies_contexts_and_credentials():
    limiter = NetworkAccessLimiter(
        probe_global_limit=4,
        probe_per_device_limit=1,
        acquire_timeout=1,
        ssh_lease_factory=None,
    )
    active = 0
    peak = 0

    async def request(context_name: str, community: str) -> None:
        nonlocal active, peak
        device = {
            "ip_address": "192.0.2.91",
            "context_name": context_name,
            "community": community,
        }
        async with limiter.async_probe(device=device, port=161):
            active += 1
            peak = max(peak, active)
            try:
                await asyncio.sleep(0.02)
            finally:
                active -= 1

    async def exercise():
        await asyncio.gather(request("Blue", "community-a"), request("Red", "community-b"))

    asyncio.run(exercise())

    assert peak == 1
    assert limiter.snapshot()["active_probes"] == 0


@pytest.mark.parametrize("kind", ["snmp", "probe"])
def test_async_gate_cancellation_and_timeout_leave_no_permits(kind):
    limiter = NetworkAccessLimiter(
        snmp_global_limit=1,
        probe_global_limit=1,
        acquire_timeout=1,
        ssh_lease_factory=None,
    )
    gate = getattr(limiter, f"async_{kind}")
    counter_name = "active_snmp" if kind == "snmp" else "active_probes"

    async def exercise():
        entered = asyncio.Event()
        release = asyncio.Event()

        async def hold():
            async with gate(device="192.0.2.94", port=161):
                entered.set()
                await release.wait()

        holder = asyncio.create_task(hold())
        await entered.wait()

        async def wait_for_slot():
            async with gate(device="192.0.2.94", port=161, timeout=1):
                pytest.fail("queued request unexpectedly entered before release")

        cancelled_waiter = asyncio.create_task(wait_for_slot())
        await asyncio.sleep(0.02)
        cancelled_waiter.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled_waiter
        with pytest.raises(NetworkAccessLimitError):
            async with gate(device="192.0.2.94", port=161, timeout=0.01):
                pytest.fail("capacity-one gate admitted a second request")

        release.set()
        await holder
        async with gate(device="192.0.2.94", port=161, timeout=0.1):
            pass

    asyncio.run(exercise())
    assert limiter.snapshot()[counter_name] == 0
    gates = limiter._snmp_device_gates if kind == "snmp" else limiter._probe_device_gates
    assert all(device_gate.idle for device_gate in gates.values())


def test_snmp_and_probe_keep_independent_capacity_budgets():
    limiter = NetworkAccessLimiter(
        snmp_global_limit=1,
        probe_global_limit=1,
        acquire_timeout=0.1,
        ssh_lease_factory=None,
    )

    async def exercise():
        async with limiter.async_snmp(device="192.0.2.92", port=161):
            async with limiter.async_probe(device="192.0.2.92", port=161):
                snapshot = limiter.snapshot()
                assert snapshot["active_snmp"] == 1
                assert snapshot["active_probes"] == 1

    asyncio.run(exercise())


def test_active_device_gate_is_not_evicted_during_bookkeeping_cleanup():
    limiter = NetworkAccessLimiter(ssh_lease_factory=None)
    gates = limiter._snmp_device_gates
    reserved = limiter._network_device_gate(gates, "192.0.2.95", 161, 1)
    assert reserved is not None

    for index in range(4100):
        idle_gate = limiter._network_device_gate(gates, f"192.0.3.{index}", 161, 1)
        assert idle_gate is not None
        idle_gate.release_reference()

    same_gate = limiter._network_device_gate(gates, "192.0.2.95", 161, 1)
    assert same_gate is reserved
    same_gate.release_reference()
    reserved.release_reference()
    assert reserved.idle


def test_async_ssh_cancellation_waits_for_thread_acquire_and_releases_lease():
    started = threading.Event()
    finish_acquire = threading.Event()

    class SharedLease:
        released = False

        def release(self):
            self.released = True

    shared_lease = SharedLease()

    def acquire_shared_lease(**_kwargs):
        started.set()
        if not finish_acquire.wait(timeout=2):
            raise TimeoutError("test lease acquisition did not finish")
        return shared_lease

    limiter = NetworkAccessLimiter(
        ssh_global_limit=1,
        ssh_per_device_limit=1,
        acquire_timeout=1,
        ssh_lease_factory=acquire_shared_lease,
    )

    async def exercise():
        async def work():
            async with limiter.async_ssh({"id": "cancel-race-device"}):
                pytest.fail("cancelled SSH operation must not begin network work")

        task = asyncio.create_task(work())
        assert await asyncio.to_thread(started.wait, 1)
        task.cancel()
        await asyncio.sleep(0)
        finish_acquire.set()
        with pytest.raises(asyncio.CancelledError):
            await task

    asyncio.run(exercise())
    assert shared_lease.released
    assert limiter.snapshot()["active_ssh"] == 0
