import { act, cleanup, renderHook } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { resetInventoryDeviceCache, useInventory } from './useInventory';
import { jsonResponse } from '../test/http';

const devices = (start: number, count: number) => Array.from({ length: count }, (_, offset) => ({
  id: `device-${start + offset}`, hostname: `device-${start + offset}`, status: 'offline',
}));
const mockPagedFetch = (firstPage = devices(0, 200)) => {
  const requestedUrls: URL[] = [];
  vi.mocked(fetch).mockImplementation(async input => {
    const url = new URL(String(input), 'http://localhost');
    requestedUrls.push(url);
    return Number(url.searchParams.get('page')) === 1
      ? jsonResponse({ items: firstPage, total: 201 })
      : jsonResponse({ items: devices(200, 1), total: 201 });
  });
  return requestedUrls;
};
const loadHook = async (mode: Parameters<typeof useInventory>[0] = 'all-light') => {
  const hook = renderHook(() => useInventory(mode));
  await act(async () => { await hook.result.current.fetchDevicesData(); });
  return hook;
};

describe('useInventory all-light mode', () => {
  beforeEach(() => { resetInventoryDeviceCache(); localStorage.setItem('netops_token', 'scope-test-a'); vi.stubGlobal('fetch', vi.fn()); });
  afterEach(() => { cleanup(); resetInventoryDeviceCache(); localStorage.removeItem('netops_token'); vi.unstubAllGlobals(); });

  it('loads every page so access workspace is not capped at 200 devices', async () => {
    const requestedUrls = mockPagedFetch();
    const { result } = await loadHook('all-light');
    expect(requestedUrls).toHaveLength(2);
    expect(requestedUrls.every(url => url.searchParams.get('include_counts') === 'false')).toBe(true);
    expect(requestedUrls.map(url => url.searchParams.get('page'))).toEqual(['1', '2']);
    expect(requestedUrls.every(url => url.searchParams.get('page_size') === '200')).toBe(true);
    expect(requestedUrls.every(url => url.searchParams.get('mode') === 'light')).toBe(true);
    expect(result.current.devices).toHaveLength(201);
    expect(result.current.devices.at(-1)?.hostname).toBe('device-200');
    expect(result.current.devicesError).toBeNull();
  });

  it('loads every network-device page for quick operations using the lightweight projection', async () => {
    const requestedUrls = mockPagedFetch();
    const { result } = await loadHook('all-network-light');
    expect(requestedUrls).toHaveLength(2);
    expect(requestedUrls.every(url => url.searchParams.get('asset_type') === 'network_device')).toBe(true);
    expect(requestedUrls.every(url => url.searchParams.get('mode') === 'light')).toBe(true);
    expect(result.current.devices).toHaveLength(201);
    expect(result.current.devicesError).toBeNull();
  });

  it.each([['all-network-light', 'light'], ['all-network-topology', 'topology']] as const)('excludes server records from %s', async (deviceFetchMode, requestMode) => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({
      items: [
        { ...devices(0, 1)[0], role: 'switch', platform: 'cisco_ios', asset_type: 'network_device' },
        { ...devices(1, 1)[0], role: 'server', platform: 'linux', asset_type: 'server' },
        { ...devices(2, 1)[0], role: 'server', platform: 'linux', asset_type: 'network_device' },
      ],
      total: 3,
    }));
    const { result } = await loadHook(deviceFetchMode);
    const requestedUrl = new URL(String(vi.mocked(fetch).mock.calls[0][0]), 'http://localhost');
    expect(requestedUrl.searchParams.get('asset_type')).toBe('network_device');
    expect(requestedUrl.searchParams.get('mode')).toBe(requestMode);
    expect(result.current.devices.map(d => d.id)).toEqual(['device-0']);
  });

  it('hides stale server devices and selections when a network-only refresh fails', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ detail: 'temporarily unavailable' }, 503));
    const { result } = renderHook(() => useInventory('all-network-light'));
    const networkDevice = { ...devices(0, 1)[0], role: 'switch', platform: 'cisco_ios', asset_type: 'network_device' };
    const serverDevice = { ...devices(1, 1)[0], role: 'server', platform: 'linux', asset_type: 'server' };
    await act(async () => { result.current.setDevices([networkDevice, serverDevice] as never); result.current.setSelectedDevice(serverDevice as never); });
    expect(result.current.devices.map(d => d.id)).toEqual(['device-0']);
    expect(result.current.selectedDevice).toBeNull();
    await act(async () => { await result.current.fetchDevicesData(); });
    expect(result.current.devices.map(d => d.id)).toEqual(['device-0']);
    expect(result.current.selectedDevice).toBeNull();
    expect(result.current.devicesError).toBe('temporarily unavailable');
  });

  it('loads every network-device page for topology while retaining interface telemetry', async () => {
    const firstPage = devices(0, 200).map((d, i) => i === 0 ? { ...d, config_history: [{ id: 'snapshot-1' }], interface_data: [{ name: 'GigabitEthernet1/0/1', status: 'up' }] } : d);
    const requestedUrls = mockPagedFetch(firstPage);
    const { result } = await loadHook('all-network-topology');
    expect(requestedUrls).toHaveLength(2);
    expect(requestedUrls.map(url => url.searchParams.get('page'))).toEqual(['1', '2']);
    expect(requestedUrls.every(url => url.searchParams.get('page_size') === '200')).toBe(true);
    expect(requestedUrls.every(url => url.searchParams.get('mode') === 'topology')).toBe(true);
    expect(requestedUrls.every(url => url.searchParams.get('asset_type') === 'network_device')).toBe(true);
    expect(result.current.devices).toHaveLength(201);
    expect(result.current.devices[0].config_history).toEqual([]);
    expect(result.current.devices[0].interface_data).toEqual([{ name: 'GigabitEthernet1/0/1', status: 'up' }]);
    expect(result.current.devicesError).toBeNull();
  });

  it.each([
    { title: 'keeps the last complete device set if a later page fails', second: () => jsonResponse({ detail: 'temporarily unavailable' }, 503), error: 'temporarily unavailable' },
    { title: 'rejects a mixed snapshot when the total changes between pages', second: () => jsonResponse({ items: devices(200, 1), total: 202 }), error: '设备列表在加载期间发生变化，请刷新重试' },
  ])('$title', async ({ second, error }) => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ items: devices(0, 200), total: 201 })).mockResolvedValueOnce(second());
    const { result } = renderHook(() => useInventory('all-light'));
    await act(async () => { result.current.setDevices([{ id: 'existing', hostname: 'previous-complete-result' } as never]); });
    await act(async () => { await result.current.fetchDevicesData(); });
    expect(result.current.devices).toHaveLength(1);
    expect(result.current.devices[0].hostname).toBe('previous-complete-result');
    expect(result.current.devicesError).toBe(error);
  });

  it('reuses a fresh authenticated page across mounts but separates asset types and forced refreshes', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ items: devices(1, 1), total: 1 })).mockResolvedValueOnce(jsonResponse({ items: devices(2, 1), total: 1 })).mockResolvedValueOnce(jsonResponse({ items: devices(3, 1), total: 1 }));
    const first = await loadHook('all-light');
    first.unmount();
    const { result } = await loadHook('all-light');
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(result.current.devices[0].id).toBe('device-1');
    await act(() => result.current.fetchDevicesData('network_device'));
    expect(result.current.devices[0].id).toBe('device-2');
    await act(() => result.current.fetchDevicesData('all', { force: true }));
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(result.current.devices[0].id).toBe('device-3');
  });

  it('isolates equal-length sessions with the same prefix even when the new request fails', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ items: devices(1, 1), total: 1 })).mockResolvedValueOnce(jsonResponse({ detail: 'offline' }, 503));
    const { result } = await loadHook('all-light');
    act(() => result.current.setSelectedDevice(result.current.devices[0]));
    localStorage.setItem('netops_token', 'scope-test-b');
    await act(() => result.current.fetchDevicesData());
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(new Headers(vi.mocked(fetch).mock.calls[1][1]?.headers).get('Authorization')).toBe('Bearer scope-test-b');
    expect(result.current.devices).toEqual([]);
    expect(result.current.selectedDevice).toBeNull();
    expect(result.current.devicesLastUpdatedAt).toBe(0);
    expect(result.current.devicesError).toBe('offline');
  });

  it.each(['reset', 'changed token'])('discards a pending page after %s before fetching more pages', async change => {
    let finish!: (value: Response) => void;
    vi.mocked(fetch).mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve; })).mockResolvedValueOnce(jsonResponse({ items: devices(500, 1), total: 1 }));
    const { result } = renderHook(() => useInventory('all-light'));
    let pending!: Promise<void>;
    act(() => { pending = result.current.fetchDevicesData(); });
    if (change === 'reset') resetInventoryDeviceCache();
    else localStorage.setItem('netops_token', 'scope-test-b');
    await act(async () => { finish(jsonResponse({ items: devices(0, 200), total: 201 })); await pending; });
    expect(fetch).toHaveBeenCalledTimes(1);
    expect(result.current.devices).toEqual([]);
    expect(result.current.devicesError).toBeNull();
    await act(() => result.current.fetchDevicesData());
    expect(result.current.devices.map(d => d.id)).toEqual(['device-500']);
  });

  it('does not let an older asset request overwrite a newer cache hit', async () => {
    let finish!: (value: Response) => void;
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ items: devices(1, 1), total: 1 })).mockReturnValueOnce(new Promise<Response>(resolve => { finish = resolve; }));
    const { result } = renderHook(() => useInventory('all-light'));
    await act(() => result.current.fetchDevicesData('network_device'));
    let pending!: Promise<void>;
    act(() => { pending = result.current.fetchDevicesData('server'); });
    await act(() => result.current.fetchDevicesData('network_device'));
    await act(async () => { finish(jsonResponse({ items: devices(2, 1), total: 1 })); await pending; });
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(result.current.devices.map(d => d.id)).toEqual(['device-1']);
  });

  it.each([401, 403])('evicts stale devices and selection after a %s response', async status => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ items: devices(1, 1), total: 1 })).mockResolvedValueOnce(jsonResponse({ detail: 'denied' }, status)).mockResolvedValueOnce(jsonResponse({ items: devices(3, 1), total: 1 }));
    const { result } = await loadHook('all-light');
    act(() => result.current.setSelectedDevice(result.current.devices[0]));
    await act(() => result.current.fetchDevicesData('all', { force: true }));
    expect(result.current.devices).toEqual([]);
    expect(result.current.selectedDevice).toBeNull();
    expect(result.current.devicesError).toBe('denied');
    await act(() => result.current.fetchDevicesData());
    expect(fetch).toHaveBeenCalledTimes(3);
    expect(result.current.devices[0].id).toBe('device-3');
    expect(result.current.devicesError).toBeNull();
  });

  it('never shares an unauthenticated inventory across requests', async () => {
    localStorage.removeItem('netops_token');
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ items: devices(1, 1), total: 1 })).mockResolvedValueOnce(jsonResponse({ items: devices(2, 1), total: 1 }));
    const { result } = await loadHook('all-light');
    await act(() => result.current.fetchDevicesData());
    expect(fetch).toHaveBeenCalledTimes(2);
    expect(result.current.devices[0].id).toBe('device-2');
  });
});
