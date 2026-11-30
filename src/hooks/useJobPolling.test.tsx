import { act, renderHook } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { ApiError } from '../api/http';
import { useJobPolling } from './useJobPolling';

afterEach(() => {
  vi.useRealTimers();
});

describe('useJobPolling', () => {
  it('stops polling after a terminal status', async () => {
    vi.useFakeTimers();
    const loadJob = vi.fn().mockResolvedValue({ status: 'succeeded' });
    const onTerminal = vi.fn();

    renderHook(() => useJobPolling({
      jobId: 'job-1',
      intervalMs: 1000,
      loadJob,
      onJob: vi.fn(),
      onTerminal,
    }));

    await act(async () => {
      await Promise.resolve();
    });

    expect(loadJob).toHaveBeenCalledTimes(1);
    expect(onTerminal).toHaveBeenCalledTimes(1);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });

    expect(loadJob).toHaveBeenCalledTimes(1);
  });

  it('keeps only one request in flight and aborts it when the job changes', async () => {
    vi.useFakeTimers();
    let finishFirst: ((job: { status: string }) => void) | undefined;
    let firstSignal: AbortSignal | undefined;
    const loadJob = vi.fn((jobId: string, signal: AbortSignal) => {
      if (jobId === 'job-1') {
        firstSignal = signal;
        return new Promise<{ status: string }>((resolve) => {
          finishFirst = resolve;
        });
      }
      return Promise.resolve({ status: 'running' });
    });

    const { rerender } = renderHook(
      ({ jobId }) => useJobPolling({
        jobId,
        intervalMs: 1000,
        loadJob,
        onJob: vi.fn(),
      }),
      { initialProps: { jobId: 'job-1' } },
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(5000);
    });
    expect(loadJob).toHaveBeenCalledTimes(1);

    rerender({ jobId: 'job-2' });
    expect(firstSignal?.aborted).toBe(true);

    await act(async () => {
      await Promise.resolve();
    });
    expect(loadJob).toHaveBeenLastCalledWith('job-2', expect.any(AbortSignal));

    await act(async () => {
      finishFirst?.({ status: 'running' });
      await Promise.resolve();
    });
    expect(loadJob).toHaveBeenCalledTimes(2);
  });

  it('stops retrying after 401 and backs off after transient failures', async () => {
    vi.useFakeTimers();
    const onUnauthorized = vi.fn();
    const loadJob = vi.fn()
      .mockRejectedValueOnce(new ApiError(401, 'Unauthorized'))
      .mockRejectedValueOnce(new ApiError(502, 'Bad gateway'))
      .mockResolvedValue({ status: 'running' });

    const { rerender } = renderHook(
      ({ jobId }) => useJobPolling({
        jobId,
        intervalMs: 1000,
        loadJob,
        onJob: vi.fn(),
        onUnauthorized,
      }),
      { initialProps: { jobId: 'job-401' } },
    );

    await act(async () => {
      await vi.advanceTimersByTimeAsync(0);
    });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(10000);
    });
    expect(loadJob).toHaveBeenCalledTimes(1);

    rerender({ jobId: 'job-502' });
    await act(async () => {
      await Promise.resolve();
    });
    expect(loadJob).toHaveBeenCalledTimes(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1999);
    });
    expect(loadJob).toHaveBeenCalledTimes(2);

    await act(async () => {
      await vi.advanceTimersByTimeAsync(1);
    });
    expect(loadJob).toHaveBeenCalledTimes(3);
  });
});
