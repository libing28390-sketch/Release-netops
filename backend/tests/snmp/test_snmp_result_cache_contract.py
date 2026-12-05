from __future__ import annotations

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event, Lock
import time
from types import SimpleNamespace

import pytest

from services import snmp_service


@pytest.fixture(autouse=True)
def isolated_result_cache(monkeypatch):
    monkeypatch.setattr(
        snmp_service,
        "_snmp_result_cache",
        type(snmp_service._snmp_result_cache)(),
    )
    monkeypatch.setattr(
        snmp_service,
        "_SNMP_INTERFACE_COLLECTION_INFLIGHT",
        {},
        raising=False,
    )
    monkeypatch.setattr(snmp_service, "_SNMP_INTERFACE_COLLECTION_SCOPE_GENERATIONS", {}, raising=False)
    monkeypatch.setattr(snmp_service, "_SNMP_INTERFACE_COLLECTION_SCOPE_ACTIVE_OWNERS", {}, raising=False)


def _successful_result():
    return snmp_service.SnmpInterfaceResult(
        [{"if_index": 7, "metadata": {"values": [1]}}],
        collection_status="success",
    )


@pytest.mark.parametrize(
    "status",
    ["partial", "timeout", "auth_failed", "empty_unverified", "disabled"],
)
def test_result_cache_rejects_unsuccessful_collection_status(status):
    key = f"error-{status}"
    result = snmp_service.SnmpInterfaceResult(
        [{"if_index": 7}], collection_status=status,
    )

    snmp_service._set_result_cache(key, result)

    assert key not in snmp_service._snmp_result_cache
    assert snmp_service._get_result_cache(key) is None


def test_result_cache_rejects_values_outside_successful_interface_result_contract():
    key = "raw-list"

    snmp_service._set_result_cache(key, [{"if_index": 7}])

    assert key not in snmp_service._snmp_result_cache
    assert snmp_service._get_result_cache(key) is None


def test_expired_result_is_removed_when_read(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(
        snmp_service, "_time", SimpleNamespace(monotonic=lambda: now[0]),
    )
    key = "expired"
    snmp_service._set_result_cache(key, _successful_result())

    now[0] += snmp_service._SNMP_RESULT_CACHE_TTL + 1
    assert snmp_service._get_result_cache(key) is None
    assert key not in snmp_service._snmp_result_cache


def test_result_cache_enforces_500_entry_lru_limit(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(
        snmp_service, "_time", SimpleNamespace(monotonic=lambda: now[0]),
    )
    for index in range(500):
        snmp_service._set_result_cache(f"entry-{index}", _successful_result())

    assert snmp_service._get_result_cache("entry-0") is not None
    snmp_service._set_result_cache("entry-500", _successful_result())

    assert len(snmp_service._snmp_result_cache) == 500
    assert "entry-0" in snmp_service._snmp_result_cache
    assert "entry-1" not in snmp_service._snmp_result_cache


def test_result_cache_enforces_estimated_byte_budget_and_skips_oversized_entry(monkeypatch):
    monkeypatch.setattr(snmp_service, "_SNMP_RESULT_CACHE_MAX_BYTES", 4096, raising=False)
    first = snmp_service.SnmpInterfaceResult(
        [{"if_index": 1, "description": "a" * 1800}], collection_status="success",
    )
    second = snmp_service.SnmpInterfaceResult(
        [{"if_index": 2, "description": "b" * 1800}], collection_status="success",
    )

    snmp_service._set_result_cache("first", first)
    snmp_service._set_result_cache("second", second)

    assert sum(entry[2] for entry in snmp_service._snmp_result_cache.values()) <= 4096
    assert "second" in snmp_service._snmp_result_cache
    assert "first" not in snmp_service._snmp_result_cache

    oversized = snmp_service.SnmpInterfaceResult(
        [{"if_index": 3, "description": "x" * 6000}], collection_status="success",
    )
    snmp_service._set_result_cache("oversized", oversized)

    assert "oversized" not in snmp_service._snmp_result_cache


def test_result_cache_deep_copies_values_on_write_and_read():
    key = "copy-isolation"
    source = _successful_result()

    snmp_service._set_result_cache(key, source)
    source[0]["metadata"]["values"].append(2)

    cached = snmp_service._get_result_cache(key)
    assert cached is not source
    assert cached[0]["metadata"]["values"] == [1]
    cached[0]["metadata"]["values"].append(3)

    second_read = snmp_service._get_result_cache(key)
    assert second_read is not cached
    assert second_read[0]["metadata"]["values"] == [1]


def test_same_key_collection_is_single_flight_across_async_loops(monkeypatch):
    calls = 0
    calls_lock = Lock()
    owner_started = Event()
    release_owner = Event()
    follower_started = Event()

    async def fake_collect(*_args, **_kwargs):
        nonlocal calls
        with calls_lock:
            calls += 1
        owner_started.set()
        await asyncio.to_thread(release_owner.wait, 5)
        return _successful_result()

    monkeypatch.setattr(
        snmp_service, "_collect_interface_data_uncached", fake_collect, raising=False,
    )

    def run_owner():
        return asyncio.run(
            snmp_service.collect_interface_data(
                "192.0.2.80", "public", cache_scope={"tenant_id": "tenant-a", "device_id": "device-a"},
            )
        )

    def run_follower():
        follower_started.set()
        return asyncio.run(
            snmp_service.collect_interface_data(
                "192.0.2.80", "public", cache_scope={"tenant_id": "tenant-a", "device_id": "device-a"},
            )
        )

    try:
        with ThreadPoolExecutor(max_workers=2) as executor:
            owner = executor.submit(run_owner)
            assert owner_started.wait(timeout=2)
            follower = executor.submit(run_follower)
            assert follower_started.wait(timeout=2)
            time.sleep(0.05)
            assert calls == 1
            assert not follower.done()
            release_owner.set()
            owner_result = owner.result(timeout=5)
            follower_result = follower.result(timeout=5)
    finally:
        release_owner.set()

    assert calls == 1
    assert owner_result == follower_result
    assert owner_result is not follower_result


def test_single_flight_failure_wakes_waiters_and_allows_immediate_retry(monkeypatch):
    calls = 0
    owner_started = asyncio.Event()
    release_owner = asyncio.Event()

    async def fake_collect(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            owner_started.set()
            await release_owner.wait()
            raise RuntimeError("synthetic collector failure")
        return _successful_result()

    monkeypatch.setattr(snmp_service, "_collect_interface_data_uncached", fake_collect, raising=False)

    async def run():
        scope = {"tenant_id": "tenant-a", "device_id": "device-a"}
        owner = asyncio.create_task(
            snmp_service.collect_interface_data("192.0.2.81", "public", cache_scope=scope)
        )
        await asyncio.wait_for(owner_started.wait(), timeout=2)
        waiter = asyncio.create_task(
            snmp_service.collect_interface_data("192.0.2.81", "public", cache_scope=scope)
        )
        await asyncio.sleep(0)
        release_owner.set()
        with pytest.raises(RuntimeError, match="synthetic collector failure"):
            await owner
        with pytest.raises(RuntimeError, match="synthetic collector failure"):
            await waiter
        assert not snmp_service._snmp_result_cache

        retried = await snmp_service.collect_interface_data(
            "192.0.2.81", "public", cache_scope=scope,
        )
        assert retried.collection_status == "success"
        assert calls == 2

    asyncio.run(run())


def test_single_flight_owner_cancellation_wakes_waiter_and_does_not_poison_retry(monkeypatch):
    calls = 0
    owner_started = asyncio.Event()
    release_owner = asyncio.Event()

    async def fake_collect(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            owner_started.set()
            await release_owner.wait()
        return _successful_result()

    monkeypatch.setattr(snmp_service, "_collect_interface_data_uncached", fake_collect, raising=False)

    async def run():
        scope = {"tenant_id": "tenant-a", "device_id": "device-a"}
        owner = asyncio.create_task(
            snmp_service.collect_interface_data("192.0.2.82", "public", cache_scope=scope)
        )
        await asyncio.wait_for(owner_started.wait(), timeout=2)
        waiter = asyncio.create_task(
            snmp_service.collect_interface_data("192.0.2.82", "public", cache_scope=scope)
        )
        await asyncio.sleep(0)
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await owner
        with pytest.raises(asyncio.CancelledError):
            await waiter

        retried = await snmp_service.collect_interface_data(
            "192.0.2.82", "public", cache_scope=scope,
        )
        assert retried.collection_status == "success"
        assert calls == 2

    asyncio.run(run())


def test_collection_cache_scope_isolation_keeps_same_scope_hit(monkeypatch):
    calls = 0

    async def fake_collect(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return _successful_result()

    monkeypatch.setattr(snmp_service, "_collect_interface_data_uncached", fake_collect, raising=False)

    async def run():
        first = await snmp_service.collect_interface_data(
            "192.0.2.83", "public", cache_scope={"tenant_id": "tenant-a", "device_id": "device-a"},
        )
        other_scope = await snmp_service.collect_interface_data(
            "192.0.2.83", "public", cache_scope={"tenant_id": "tenant-b", "device_id": "device-b"},
        )
        first_again = await snmp_service.collect_interface_data(
            "192.0.2.83", "public", cache_scope={"device_id": "device-a", "tenant_id": "tenant-a"},
        )
        assert calls == 2
        assert first == first_again
        assert other_scope == first

    asyncio.run(run())


def test_device_scope_invalidation_clears_all_tenant_scopes_for_that_device(monkeypatch):
    calls = 0
    health_calls = 0

    async def fake_collect(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        return _successful_result()

    async def fake_health(*_args, **_kwargs):
        nonlocal health_calls
        health_calls += 1
        return _successful_result()

    monkeypatch.setattr(snmp_service, "_collect_interface_data_uncached", fake_collect, raising=False)
    monkeypatch.setattr(snmp_service, "_collect_interface_health_uncached", fake_health, raising=False)

    async def run():
        await snmp_service.collect_interface_data(
            "192.0.2.84", "public", cache_scope={"tenant_id": "tenant-a", "device_id": "device-a"},
        )
        await snmp_service.collect_interface_data(
            "192.0.2.84", "public", cache_scope={"tenant_id": "tenant-b", "device_id": "device-a"},
        )
        await snmp_service.collect_interface_data(
            "192.0.2.84", "public", cache_scope={"tenant_id": "tenant-a", "device_id": "device-b"},
        )
        await snmp_service.collect_interface_health(
            "192.0.2.84", "public", cache_scope={"tenant_id": "tenant-a", "device_id": "device-a"},
        )
        assert calls == 3
        assert health_calls == 1
        assert snmp_service.invalidate_snmp_result_cache_scope("device-a") == 3
        await snmp_service.collect_interface_data(
            "192.0.2.84", "public", cache_scope={"tenant_id": "tenant-a", "device_id": "device-a"},
        )
        await snmp_service.collect_interface_health(
            "192.0.2.84", "public", cache_scope={"tenant_id": "tenant-a", "device_id": "device-a"},
        )
        await snmp_service.collect_interface_data(
            "192.0.2.84", "public", cache_scope={"tenant_id": "tenant-a", "device_id": "device-b"},
        )
        assert calls == 4
        assert health_calls == 2

    asyncio.run(run())


def test_device_scope_invalidation_fences_in_flight_result_and_wakes_waiters(monkeypatch):
    calls = 0
    owner_started = asyncio.Event()
    release_owner = asyncio.Event()
    scope = {"tenant_id": "tenant-a", "device_id": "device-delete-race"}

    async def fake_collect(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            owner_started.set()
            await release_owner.wait()
        return _successful_result()

    monkeypatch.setattr(snmp_service, "_collect_interface_data_uncached", fake_collect, raising=False)

    async def run():
        owner = asyncio.create_task(
            snmp_service.collect_interface_data("192.0.2.85", "public", cache_scope=scope)
        )
        await owner_started.wait()
        waiter = asyncio.create_task(
            snmp_service.collect_interface_data("192.0.2.85", "public", cache_scope=scope)
        )
        await asyncio.sleep(0)

        assert snmp_service.invalidate_snmp_result_cache_scope("device-delete-race") == 0
        with pytest.raises(RuntimeError, match="cache scope was invalidated"):
            await waiter
        release_owner.set()
        assert (await owner).collection_status == "success"
        assert not snmp_service._snmp_result_cache

        retried = await snmp_service.collect_interface_data(
            "192.0.2.85", "public", cache_scope=scope,
        )
        assert retried.collection_status == "success"
        assert calls == 2

    asyncio.run(run())


def test_health_cache_scope_isolation_and_separate_collection_type(monkeypatch):
    health_calls = 0
    data_calls = 0

    async def fake_health(*_args, **_kwargs):
        nonlocal health_calls
        health_calls += 1
        return _successful_result()

    async def fake_data(*_args, **_kwargs):
        nonlocal data_calls
        data_calls += 1
        return _successful_result()

    monkeypatch.setattr(snmp_service, "_collect_interface_health_uncached", fake_health, raising=False)
    monkeypatch.setattr(snmp_service, "_collect_interface_data_uncached", fake_data, raising=False)

    async def run():
        scope_a = {"tenant_id": "tenant-a", "device_id": "health-device-a"}
        scope_b = {"tenant_id": "tenant-b", "device_id": "health-device-b"}
        await snmp_service.collect_interface_health("192.0.2.86", "public", cache_scope=scope_a)
        await snmp_service.collect_interface_health("192.0.2.86", "public", cache_scope=scope_b)
        await snmp_service.collect_interface_health("192.0.2.86", "public", cache_scope=scope_a)
        await snmp_service.collect_interface_data("192.0.2.86", "public", cache_scope=scope_a)
        assert health_calls == 2
        assert data_calls == 1

    asyncio.run(run())


def test_health_same_key_single_flight_failure_is_not_cached_and_can_retry(monkeypatch):
    calls = 0
    owner_started = asyncio.Event()
    release_owner = asyncio.Event()
    scope = {"tenant_id": "tenant-a", "device_id": "health-retry-device"}

    async def fake_health(*_args, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            owner_started.set()
            await release_owner.wait()
            raise RuntimeError("synthetic health walk failure")
        return _successful_result()

    monkeypatch.setattr(snmp_service, "_collect_interface_health_uncached", fake_health, raising=False)

    async def run():
        owner = asyncio.create_task(
            snmp_service.collect_interface_health("192.0.2.87", "public", cache_scope=scope)
        )
        await asyncio.wait_for(owner_started.wait(), timeout=2)
        waiter = asyncio.create_task(
            snmp_service.collect_interface_health("192.0.2.87", "public", cache_scope=scope)
        )
        await asyncio.sleep(0)
        release_owner.set()
        with pytest.raises(RuntimeError, match="synthetic health walk failure"):
            await owner
        with pytest.raises(RuntimeError, match="synthetic health walk failure"):
            await waiter
        assert not snmp_service._snmp_result_cache

        result = await snmp_service.collect_interface_health(
            "192.0.2.87", "public", cache_scope=scope,
        )
        assert result.collection_status == "success"
        assert calls == 2

    asyncio.run(run())
