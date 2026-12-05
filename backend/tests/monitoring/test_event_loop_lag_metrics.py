from __future__ import annotations

import asyncio
import time

from core.metrics import MetricsRegistry
from core.event_loop_lag import EventLoopLagSampler


def test_event_loop_lag_sampler_records_delay_and_stops_cleanly() -> None:
    registry = MetricsRegistry()
    sampler = EventLoopLagSampler(registry=registry, interval_seconds=0.01)

    async def exercise() -> None:
        async with sampler:
            task = sampler.start()
            assert sampler.start() is task
            await asyncio.sleep(0.03)
            time.sleep(0.04)
            await asyncio.sleep(0.03)
        assert task.done()
        assert not sampler.is_running

    asyncio.run(exercise())

    metrics = registry.get_metrics()
    assert metrics["event_loop_lag_max_seconds"] >= 0.02
    assert metrics["event_loop_lag_sample_count"] <= 60
