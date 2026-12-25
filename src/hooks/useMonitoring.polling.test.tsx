import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, expect, it, vi } from 'vitest';
import { useMonitoringStore } from '../store/monitoringStore';
import { useMonitoring } from './useMonitoring';

const calls: { url: string; signal?: AbortSignal | null }[] = [];
const requests = (part: string) => calls.filter(({ url }) => url.includes(part));
const usePage = () => useMonitoring({ isAuthenticated: true, activeTab: 'monitoring', language: 'en' });

beforeEach(() => {
  vi.useFakeTimers();
  calls.length = 0;
  useMonitoringStore.getState().resetMonitoringState();
  vi.stubGlobal('fetch', vi.fn((url: RequestInfo | URL, options?: RequestInit) => {
    calls.push({ url: String(url), signal: options?.signal });
    return new Promise<Response>(() => {});
  }));
});
afterEach(() => { cleanup(); useMonitoringStore.getState().resetMonitoringState(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

it('preserves independent monitor intervals and forced initial overview', () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  const { unmount } = renderHook(usePage);
  expect(requests('/overview').map(x => x.url)).toEqual(['/api/monitoring/overview?force_refresh=1']);
  expect(requests('/health/resources')).toHaveLength(1);
  expect(requests('/device-health/history')).toHaveLength(1);
  expect(requests('/outbound-status')).toHaveLength(1);
  act(() => vi.advanceTimersByTime(10_000));
  expect(requests('/overview').map(x => x.url)).toEqual([ '/api/monitoring/overview?force_refresh=1', '/api/monitoring/overview', '/api/monitoring/overview', ]);
  expect(requests('/alerts?')).toHaveLength(2);
  expect(requests('/incidents?')).toHaveLength(2);
  expect(requests('/health/resources')).toHaveLength(1);
  act(() => vi.advanceTimersByTime(20_000));
  expect(requests('/health/resources')).toHaveLength(2);
  expect(requests('/device-health/history')).toHaveLength(2);
  expect(requests('/outbound-status')).toHaveLength(2);
  expect(requests('/overview')[0].signal?.aborted).toBe(true);
  unmount();
  expect(calls.every(({ signal }) => signal?.aborted)).toBe(true);
});

it('aborts even the one-shot hidden-page reads without adding background polls', () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('hidden');
  const { unmount } = renderHook(usePage);
  expect(requests('/overview').length).toBeGreaterThan(0);
  const before = calls.length;
  act(() => vi.advanceTimersByTime(60_000));
  expect(calls).toHaveLength(before);
  unmount();
  expect(calls.every(({ signal }) => signal?.aborted)).toBe(true);
});

