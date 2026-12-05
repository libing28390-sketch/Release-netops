"""Bounded process-local event loop lag sampling."""

from __future__ import annotations

import asyncio
from typing import Any

from core.metrics import metrics_registry


class EventLoopLagSampler:
    """Sample scheduler delay once per interval and stop with the app lifespan."""

    def __init__(self, *, registry: Any = metrics_registry, interval_seconds: float = 1.0) -> None:
        self._registry = registry
        self._interval_seconds = max(0.01, float(interval_seconds))
        self._task: asyncio.Task[None] | None = None

    @property
    def is_running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> asyncio.Task[None]:
        if self.is_running:
            return self._task
        self._task = asyncio.create_task(self._run(), name="nexora-event-loop-lag")
        return self._task

    async def __aenter__(self) -> "EventLoopLagSampler":
        self.start()
        return self

    async def __aexit__(self, _exc_type, _exc_value, _traceback) -> None:
        await self.stop()

    async def stop(self) -> None:
        task = self._task
        if task is None:
            return
        task.cancel()
        try:
            await asyncio.gather(task, return_exceptions=True)
        finally:
            if self._task is task:
                self._task = None

    async def _run(self) -> None:
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._interval_seconds
        while True:
            await asyncio.sleep(max(0.0, deadline - loop.time()))
            now = loop.time()
            self._registry.record_event_loop_lag(max(0.0, now - deadline))
            deadline += self._interval_seconds
            if deadline <= now:
                # Skip missed intervals after a stall instead of producing a
                # burst of synthetic lag samples while catching up.
                deadline = now + self._interval_seconds


__all__ = ["EventLoopLagSampler"]
