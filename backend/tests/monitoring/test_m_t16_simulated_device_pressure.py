from __future__ import annotations

import asyncio

import pytest

from services.network_access_limiter import NetworkAccessLimiter


@pytest.mark.parametrize("device_count", [300, 1_000, 3_000])
def test_snmp_gate_handles_simulated_device_fleet(device_count: int) -> None:
    limiter = NetworkAccessLimiter(
        snmp_global_limit=32,
        snmp_per_device_limit=1,
        acquire_timeout=30,
        ssh_lease_factory=None,
    )
    active = 0
    peak_global = 0
    active_by_device: dict[int, int] = {}
    peak_by_device: dict[int, int] = {}

    async def poll(device_index: int) -> None:
        nonlocal active, peak_global
        octet3, offset = divmod(device_index, 254)
        address = f"198.18.{octet3}.{offset + 1}"
        async with limiter.async_snmp(device=address, port=161, timeout=30):
            active += 1
            active_by_device[device_index] = active_by_device.get(device_index, 0) + 1
            peak_global = max(peak_global, active)
            peak_by_device[device_index] = max(
                peak_by_device.get(device_index, 0),
                active_by_device[device_index],
            )
            try:
                await asyncio.sleep(0.001)
            finally:
                active -= 1
                active_by_device[device_index] -= 1

    async def exercise() -> None:
        await asyncio.wait_for(
            asyncio.gather(
                *(poll(device) for device in range(device_count) for _ in range(2))
            ),
            timeout=60,
        )

    asyncio.run(exercise())

    snapshot = limiter.snapshot()
    assert peak_global <= 32
    assert max(peak_by_device.values(), default=0) <= 1
    assert active == 0
    assert snapshot["active_snmp"] == 0
    assert snapshot["active_probes"] == 0
