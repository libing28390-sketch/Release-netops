import { useEffect } from 'react';
import { ApiError } from '../api/http';

export interface PollableJob {
  status?: unknown;
}

export interface UseJobPollingOptions<T extends PollableJob> {
  jobId?: string | null;
  enabled?: boolean;
  intervalMs?: number;
  timeoutMs?: number;
  maxRetryMs?: number;
  loadJob: (jobId: string, signal: AbortSignal) => Promise<T>;
  onJob: (job: T) => void;
  onTerminal?: (job: T) => void | Promise<void>;
  onUnauthorized?: (error: ApiError) => void;
}

const TERMINAL_JOB_STATUSES = new Set([
  'succeeded',
  'partially_failed',
  'failed',
  'cancelled',
  'timeout',
  'completed',
  'complete',
  'success',
  'finished',
]);

export function isTerminalJobStatus(status: unknown): boolean {
  return TERMINAL_JOB_STATUSES.has(String(status || '').trim().toLowerCase());
}

export function useJobPolling<T extends PollableJob>({
  jobId,
  enabled = true,
  intervalMs = 3000,
  timeoutMs = 15000,
  maxRetryMs = 30000,
  loadJob,
  onJob,
  onTerminal,
  onUnauthorized,
}: UseJobPollingOptions<T>): void {
  useEffect(() => {
    const activeJobId = String(jobId || '').trim();
    if (!enabled || !activeJobId) return undefined;

    let disposed = false;
    let timer: number | undefined;
    let timeoutTimer: number | undefined;
    let activeController: AbortController | undefined;
    let retryDelay = Math.max(250, intervalMs);

    const poll = async () => {
      const controller = new AbortController();
      activeController = controller;
      let timedOut = false;
      timeoutTimer = window.setTimeout(() => {
        timedOut = true;
        controller.abort();
      }, Math.max(1000, timeoutMs));

      let terminal = false;
      try {
        const job = await loadJob(activeJobId, controller.signal);
        if (disposed) return;

        onJob(job);
        retryDelay = Math.max(250, intervalMs);
        terminal = isTerminalJobStatus(job.status);
        if (terminal) await onTerminal?.(job);
      } catch (error) {
        if (disposed || terminal) return;
        if (error instanceof ApiError && error.status === 401) {
          onUnauthorized?.(error);
          return;
        }
        if (controller.signal.aborted && !timedOut) return;
        retryDelay = Math.min(
          Math.max(retryDelay * 2, intervalMs),
          Math.max(intervalMs, maxRetryMs),
        );
      } finally {
        if (timeoutTimer !== undefined) window.clearTimeout(timeoutTimer);
        if (activeController === controller) activeController = undefined;
      }

      if (!disposed && !terminal) {
        timer = window.setTimeout(() => void poll(), retryDelay);
      }
    };

    void poll();

    return () => {
      disposed = true;
      if (timer !== undefined) window.clearTimeout(timer);
      if (timeoutTimer !== undefined) window.clearTimeout(timeoutTimer);
      activeController?.abort();
    };
  }, [
    enabled,
    intervalMs,
    jobId,
    loadJob,
    maxRetryMs,
    onJob,
    onTerminal,
    onUnauthorized,
    timeoutMs,
  ]);
}
