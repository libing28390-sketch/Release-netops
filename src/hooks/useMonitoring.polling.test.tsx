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
  useMonitoringStore.getState().setMonitorPageVisible(true);
  vi.stubGlobal('fetch', vi.fn((url: RequestInfo | URL, options?: RequestInit) => {
    calls.push({ url: String(url), signal: options?.signal });
    if (String(url).includes('/overview')) return Promise.resolve(new Response('{}'));
    return new Promise<Response>(() => {});
  }));
});
afterEach(() => { cleanup(); useMonitoringStore.getState().resetMonitoringState(); vi.restoreAllMocks(); vi.unstubAllGlobals(); vi.useRealTimers(); });

it('preserves independent monitor intervals and forced initial overview', async () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  const { unmount } = renderHook(usePage);
  expect(requests('/overview').map(x => x.url)).toEqual(['/api/monitoring/overview?force_refresh=1']);
  expect(requests('/health/resources')).toHaveLength(1);
  expect(requests('/device-health/history')).toHaveLength(1);
  expect(requests('/outbound-status')).toHaveLength(1);
  await act(async () => { await vi.advanceTimersByTimeAsync(10_000); });
  expect(requests('/overview').map(x => x.url)).toEqual([ '/api/monitoring/overview?force_refresh=1', '/api/monitoring/overview', '/api/monitoring/overview', ]);
  expect(requests('/alerts?')).toHaveLength(2);
  expect(requests('/incidents?')).toHaveLength(2);
  expect(requests('/health/resources')).toHaveLength(1);
  await act(async () => { await vi.advanceTimersByTimeAsync(20_000); });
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


it('polls once across app and telemetry page, and pauses page ticks', async () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  const props = { isAuthenticated: true, activeTab: 'monitoring', language: 'en' };
  const { rerender } = renderHook((autoRefresh: boolean) => {
    useMonitoring({ ...props, pageManaged: true });
    return useMonitoring({ ...props, pollHost: false, pollOutbound: false, autoRefresh });
  }, { initialProps: true });
  await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
  const counts = () => ['/overview', '/alerts?', '/incidents?', '/device-health/history'].map(path => requests(path).length);
  expect(counts()).toEqual([7, 4, 4, 2]);
  expect(requests('/health/resources')).toHaveLength(2);
  expect(requests('/outbound-status')).toHaveLength(2);
  rerender(false);
  await act(async () => { await vi.advanceTimersByTimeAsync(30000); });
  expect(counts()).toEqual([7, 4, 4, 2]);
  rerender(true);
  await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
  expect(requests('/overview')).toHaveLength(8);
});

it('lets slow device reads finish and cancels them on device change', () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  renderHook(usePage);
  const select = (id: string) => act(() => useMonitoringStore.getState().setMonitorSelectedDevice({ id } as any));
  select('dev-a');
  act(() => vi.advanceTimersByTime(60000));
  expect(requests('/device/dev-a/realtime')).toHaveLength(1);
  expect(requests('/device/dev-a/trend')).toHaveLength(1);
  expect(requests('/device/dev-a/')[0].signal?.aborted).toBe(false);
  select('dev-b');
  expect(requests('/device/dev-a/').every(x => x.signal?.aborted)).toBe(true);
  expect(requests('/device/dev-b/')).toHaveLength(2);
});

it('only requests compact anomaly data when explicitly selected', () => {
  const { result } = renderHook(usePage);
  void result.current.fetchMonitoringCollectionStatus();
  void result.current.fetchMonitoringCollectionStatus(undefined, 20);
  expect(requests('/collection-status').map(x => x.url)).toEqual([
    '/api/monitoring/collection-status', '/api/monitoring/collection-status?anomaly_limit=20',
  ]);
});

it('allows a slow overview to finish and retries stalled requests after 30 seconds', () => {
  vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
  vi.mocked(fetch).mockImplementation((url, options) => {
    calls.push({ url: String(url), signal: options?.signal });
    return new Promise<Response>(() => {});
  });
  const { unmount } = renderHook(usePage);
  act(() => vi.advanceTimersByTime(25000));
  expect(requests('/overview')).toHaveLength(1);
  expect(requests('/overview')[0].signal?.aborted).toBe(false);
  act(() => vi.advanceTimersByTime(5000));
  expect(requests('/overview')).toHaveLength(2);
  expect(requests('/overview')[0].signal?.aborted).toBe(true);
  unmount();
  expect(requests('/overview')[1].signal?.aborted).toBe(true);
});
