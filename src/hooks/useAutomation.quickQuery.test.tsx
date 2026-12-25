import { act, renderHook } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { useAutomation } from './useAutomation';

afterEach(() => vi.unstubAllGlobals());

it('keeps the selected device identity and reports a failed business result', async () => {
  const device = { id: 'device-a', hostname: 'switch-a', ip_address: '192.0.2.1', platform: 'h3c_comware' };
  vi.stubGlobal('fetch', vi.fn().mockResolvedValue({
    ok: true,
    json: async () => ({
      categories: [{success: false, commands: ['display version'], records: [{ Hostname: 'parsed-name', 'IP Address': '192.0.2.99', version: '3.40' }], parse_status: 'matched',}],
    }),
  }));
  const { result, unmount } = renderHook(() => useAutomation({
    currentUser: { role: 'Administrator' } as never,
    isAuthenticated: false,
    language: 'zh',
    showToast: vi.fn(),
    navigate: vi.fn(),
    setSelectedDevice: vi.fn(),
    devices: [device],
    selectedDevice: device,
    activeTab: 'assets',
    automationPage: '',
  }));
  await act(async () => result.current.runQuickQuery('version', 'display version'));
  expect(result.current.quickQueryStructured.categories[0].records[0]).toMatchObject({ Hostname: 'switch-a', 'IP Address': '192.0.2.1', version: '3.40', });
  expect(result.current.quickQueryStructured.device_results[0].request_status).toBe('failed');
  expect(result.current.quickQueryTable.deviceResults).toHaveLength(1);
  unmount();
});

it('skips unsupported devices and bounds concurrent quick-query requests to 5', async () => {
  const batchDevices = Array.from({ length: 8 }, (_, idx) => ({
    id: `dev-${idx + 1}`,
    hostname: `sw-${idx + 1}`,
    ip_address: `10.0.0.${idx + 1}`,
    platform: 'huawei_vrp',
  }));
  let inFlight = 0;
  let peakInFlight = 0;
  const calledUrls: string[] = [];
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async (input: RequestInfo | URL) => {
    calledUrls.push(String(input));
    inFlight += 1;
    peakInFlight = Math.max(peakInFlight, inFlight);
    await new Promise((resolve) => setTimeout(resolve, 15));
    inFlight -= 1;
    return {
      ok: true,
      json: async () => ({
        categories: [{ success: true, commands: ['display bgp peer'], records: [{ peer: '1.1.1.1', state: 'Established' }], parse_status: 'matched', parser: 'auto-table' }],
      }),
    };
  }));
  const { result, unmount } = renderHook(() => useAutomation({
    currentUser: { role: 'Administrator' } as never,
    isAuthenticated: false,
    language: 'zh',
    showToast: vi.fn(),
    navigate: vi.fn(),
    setSelectedDevice: vi.fn(),
    devices: batchDevices,
    selectedDevice: null,
    activeTab: 'assets',
    automationPage: '',
  }));
  act(() => {
    result.current.setBatchMode(true);
    result.current.setBatchDeviceIds(batchDevices.map((d) => d.id));
  });
  await act(async () => result.current.runQuickQuery('BGP邻居', 'display bgp peer', 'bgp', 'normal', {
    targetDeviceIds: ['dev-1', 'dev-2', 'dev-3', 'dev-4', 'dev-5', 'dev-6', 'dev-7'],
    skippedDevices: [{ device_id: 'dev-8', hostname: 'sw-8', reason: '设备角色 (access) 不适用该查询' }],
    actionCode: 'get_bgp_neighbors',
  }));
  expect(calledUrls).toHaveLength(7);
  expect(calledUrls.some((u) => u.includes('dev-8'))).toBe(false);
  expect(peakInFlight).toBeLessThanOrEqual(5);
  expect(result.current.quickQueryTable.deviceResults).toHaveLength(8);
  const skippedEntry = result.current.quickQueryTable.deviceResults?.find((item) => item.device_id === 'dev-8');
  expect(skippedEntry?.request_status).toBe('skipped');
  expect(skippedEntry?.skip_reason).toContain('access');
  unmount();
});

