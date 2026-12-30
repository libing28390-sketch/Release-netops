import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from '@testing-library/react';
import { resolveRouteModule, resolveRoutePaidModule } from '../domain/licenseModules';
import LicensePanel from '../components/LicensePanel';
import { getMissingAssetRequiredFields } from '../pages/AssetManagement/requiredFields';
import { StaticPortImportModal } from '../pages/OdfManagement/StaticPortImportModal';
import { DevicePortMatrix } from '../pages/RackManagement/components/DevicePortMatrix';
import { RackDeviceTooltip } from '../pages/RackManagement/Rack3D/RackDeviceTooltip';
import type { RackDeviceVM } from '../pages/RackManagement/types';
import { deferred, jsonResponse, stubFetchRoutes } from '../test/http';
import {
  resetSystemInfoCache,
  SYSTEM_LICENSE_REVISION_KEY,
  useSystem,
  type SystemLicenseInfo,
} from './useSystem';

const lic = (overrides: Partial<SystemLicenseInfo> = {}): SystemLicenseInfo => ({
  valid: true,
  tier: 'commercial',
  effective_state: 'active',
  policy_version: 2,
  policy_revision: 1,
  customer_id: 'acme',
  edition: 'Standard',
  expiration_date: null,
  current_version: '1.11.1',
  modules: ['cmdb'],
  readonly_modules: [],
  ...overrides,
});

const sysInfo = (license: SystemLicenseInfo) => ({
  version: '1.11.1',
  edition: license.edition,
  build_date: '2026-12-22',
  project_name: 'Nexora',
  system_name: 'Nexora',
  license,
});

const infoResponse = (license: SystemLicenseInfo) => jsonResponse(sysInfo(license));

const fireStorage = (key: string | null) => {
  act(() => {
    window.dispatchEvent(new StorageEvent('storage', { key }));
  });
};

const mount = async () => {
  const hook = renderHook(() => useSystem());
  await waitFor(() => expect(hook.result.current.loading).toBe(false));
  return hook;
};

describe('PR06 useSystem fail-closed entitlement resolution', () => {
  beforeEach(() => {
    localStorage.clear();
    resetSystemInfoCache();
  });
  afterEach(() => {
    cleanup();
    resetSystemInfoCache();
    localStorage.clear();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('never renders anonymous or previous-account policy during same-tab login', async () => {
    const privateResult = deferred<Response>();
    const anonymous = lic({ modules: undefined, effective_state: 'minimal_recovery' });
    const fetchMock = stubFetchRoutes((_url, init) => new Headers(init?.headers).has('Authorization')
      ? privateResult.promise : infoResponse(anonymous));
    const { result, rerender } = await mount();
    expect(result.current.isMinimalRecovery).toBe(true);
    localStorage.setItem('netops_token', 'signed-in');
    rerender();
    expect(result.current.systemInfo).toBeNull();
    expect(result.current.isMinimalRecovery).toBe(false);
    expect(result.current.loading).toBe(true);
    await act(async () => {
      const pending = result.current.fetchSystemInfo();
      privateResult.resolve(infoResponse(lic({ modules: ['monitoring'] })));
      await pending;
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(result.current.hasModule('monitoring')).toBe(true);
    localStorage.setItem('netops_token', 'another-account');
    rerender();
    expect(result.current.hasModule('monitoring')).toBe(false);
    expect(result.current.loading).toBe(true);
  });

  it('does not treat a redacted response to an authenticated request as a recovery policy', async () => {
    localStorage.setItem('netops_token', 'expired-session');
    stubFetchRoutes(() => infoResponse(lic({ modules: undefined })));
    const { result } = await mount();
    expect(result.current.systemInfo).toBeNull();
    expect(result.current.error).toBeTruthy();
    expect(result.current.hasModule('cmdb')).toBe(false);
  });

  it('hasModule is false for every module while system info is still loading', async () => {
    const gate = deferred<Response>();
    stubFetchRoutes(() => gate.promise);
    const { result } = renderHook(() => useSystem());
    expect(result.current.loading).toBe(true);
    for (const mod of ['cmdb', 'dcim', 'monitoring', 'pam', 'ai', 'topology']) {
      expect(result.current.hasModule(mod)).toBe(false);
    }
    expect(result.current.isFeatureEnabled('assets')).toBe(false);
    gate.resolve(infoResponse(lic({ modules: ['cmdb'] })));
    await waitFor(() => expect(result.current.loading).toBe(false));
    expect(result.current.hasModule('cmdb')).toBe(true);
  });

  it('hasModule stays false when the fetch fails or the license omits modules', async () => {
    stubFetchRoutes(() => jsonResponse({ detail: 'boom' }, 500));
    const failed = await mount();
    expect(failed.result.current.error).toBe('HTTP 500');
    expect(failed.result.current.hasModule('cmdb')).toBe(false);
    failed.unmount();

    resetSystemInfoCache();
    const noModules = lic();
    delete noModules.modules;
    stubFetchRoutes(() => infoResponse(noModules));
    const missing = await mount();
    expect(missing.result.current.hasModule('cmdb')).toBe(false);
    expect(missing.result.current.isFeatureEnabled('assets')).toBe(false);
  });

  it('minimal_recovery denies every module even if modules are listed', async () => {
    stubFetchRoutes(() => infoResponse(lic({
      valid: false, tier: 'recovery', effective_state: 'minimal_recovery', requires_activation: true,
      modules: ['cmdb', 'dcim', 'monitoring'],
    })));
    const { result } = await mount();
    expect(result.current.effectiveState).toBe('minimal_recovery');
    expect(result.current.isMinimalRecovery).toBe(true);
    expect(result.current.isExpiredReadonly).toBe(false);
    for (const mod of ['cmdb', 'dcim', 'monitoring']) expect(result.current.hasModule(mod)).toBe(false);
    expect(result.current.isReadOnlyModule('cmdb')).toBe(false);
    expect(result.current.isFeatureEnabled('assets')).toBe(false);
  });

  it('resolves exactly [cmdb] vs [cmdb, dcim]', async () => {
    stubFetchRoutes(() => infoResponse(lic({ modules: ['cmdb'] })));
    const cmdbOnly = await mount();
    expect(cmdbOnly.result.current.hasModule('cmdb')).toBe(true);
    for (const mod of ['dcim', 'monitoring', 'pam', 'ai', 'topology', 'automation', 'enterprise']) {
      expect(cmdbOnly.result.current.hasModule(mod)).toBe(false);
    }
    expect(cmdbOnly.result.current.isFeatureEnabled('assets')).toBe(true);
    expect(cmdbOnly.result.current.isFeatureEnabled('compliance')).toBe(false);
    expect(cmdbOnly.result.current.isFeatureEnabled('monitoring_advanced')).toBe(false);
    expect(cmdbOnly.result.current.isReadOnlyModule('cmdb')).toBe(false);
    cmdbOnly.unmount();

    resetSystemInfoCache();
    stubFetchRoutes(() => infoResponse(lic({ modules: ['cmdb', 'dcim'], policy_revision: 2 })));
    const withDcim = await mount();
    expect(withDcim.result.current.hasModule('cmdb')).toBe(true);
    expect(withDcim.result.current.hasModule('dcim')).toBe(true);
    for (const mod of ['monitoring', 'pam', 'ai', 'topology']) {
      expect(withDcim.result.current.hasModule(mod)).toBe(false);
    }
  });

  it('expired_readonly: no writable module, read-only only for readonly_modules', async () => {
    stubFetchRoutes(() => infoResponse(lic({
      valid: false, tier: 'expired_readonly', effective_state: 'expired_readonly',
      modules: ['cmdb', 'dcim'], readonly_modules: ['cmdb'],
    })));
    const { result } = await mount();
    expect(result.current.isExpiredReadonly).toBe(true);
    expect(result.current.isMinimalRecovery).toBe(false);
    expect(result.current.hasModule('cmdb')).toBe(false);
    expect(result.current.hasModule('dcim')).toBe(false);
    expect(result.current.isReadOnlyModule('cmdb')).toBe(true);
    expect(result.current.isReadOnlyModule('dcim')).toBe(false);
    expect(result.current.isReadOnlyModule('monitoring')).toBe(false);
    expect(result.current.isFeatureEnabled('assets')).toBe(true);
    expect(result.current.isFeatureEnabled('compliance')).toBe(false);
  });

  it('isReadOnlyModule is false unless effective_state is expired_readonly', async () => {
    stubFetchRoutes(() => infoResponse(lic({ modules: ['cmdb'], readonly_modules: ['cmdb'] })));
    const { result } = await mount();
    expect(result.current.isExpiredReadonly).toBe(false);
    expect(result.current.isReadOnlyModule('cmdb')).toBe(false);
    expect(result.current.hasModule('cmdb')).toBe(true);
  });

  it('ignores an out-of-order late response (older request resolves last)', async () => {
    const first = deferred<Response>();
    const second = deferred<Response>();
    const queue = [first, second];
    const fetchMock = stubFetchRoutes(() => queue.shift()!.promise);
    const { result } = renderHook(() => useSystem());
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    let forced!: Promise<unknown>;
    act(() => { forced = result.current.fetchSystemInfo(true); });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));

    second.resolve(infoResponse(lic({ modules: ['cmdb', 'dcim'], policy_revision: 5 })));
    await act(async () => { await forced; });
    expect(result.current.hasModule('dcim')).toBe(true);

    first.resolve(infoResponse(lic({ modules: ['cmdb'], policy_revision: 4 })));
    await act(async () => { await first.promise; await Promise.resolve(); await Promise.resolve(); });
    expect(result.current.systemInfo?.license.policy_revision).toBe(5);
    expect(result.current.hasModule('dcim')).toBe(true);
  });

  it('logout clears the cached entitlement and does not refetch without a token', async () => {
    localStorage.setItem('netops_token', 'tok-a');
    const fetchMock = stubFetchRoutes(() => infoResponse(lic({ modules: ['cmdb', 'dcim'] })));
    const { result } = await mount();
    expect(result.current.hasModule('dcim')).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    localStorage.removeItem('netops_token');
    fireStorage('netops_token');
    await waitFor(() => expect(result.current.systemInfo).toBeNull());
    expect(result.current.hasModule('cmdb')).toBe(false);
    expect(result.current.hasModule('dcim')).toBe(false);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // A fresh hook after logout must not reuse the previous account's cache.
    const next = renderHook(() => useSystem());
    expect(next.result.current.systemInfo).toBeNull();
    expect(next.result.current.hasModule('dcim')).toBe(false);
  });

  it('account switch drops the old entitlement immediately and ignores the old token late response', async () => {
    localStorage.setItem('netops_token', 'tok-a');
    const lateOld = deferred<Response>();
    const newer = deferred<Response>();
    const fetchMock = stubFetchRoutes((_url, init) => {
      const auth = new Headers(init?.headers).get('Authorization');
      return auth === 'Bearer tok-b' ? newer.promise : (auth === 'Bearer tok-a' ? lateOld.promise : undefined);
    });
    const { result } = renderHook(() => useSystem());
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));

    localStorage.setItem('netops_token', 'tok-b');
    fireStorage('netops_token');
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(result.current.loading).toBe(true);
    expect(result.current.hasModule('cmdb')).toBe(false);

    // Old account answers late with a wide license: must be discarded and must not clear loading.
    lateOld.resolve(infoResponse(lic({ modules: ['cmdb', 'dcim', 'monitoring', 'pam'], customer_id: 'account-a' })));
    await act(async () => { await lateOld.promise; await Promise.resolve(); await Promise.resolve(); });
    expect(result.current.loading).toBe(true);
    expect(result.current.systemInfo?.license?.customer_id).not.toBe('account-a');
    expect(result.current.hasModule('monitoring')).toBe(false);
    expect(result.current.hasModule('pam')).toBe(false);

    newer.resolve(infoResponse(lic({ modules: ['cmdb'], customer_id: 'account-b' })));
    await waitFor(() => expect(result.current.systemInfo?.license?.customer_id).toBe('account-b'));
    expect(result.current.loading).toBe(false);
    expect(result.current.hasModule('cmdb')).toBe(true);
    expect(result.current.hasModule('monitoring')).toBe(false);
  });

  it('cross-tab license revision storage event forces a refresh with the new modules', async () => {
    localStorage.setItem('netops_token', 'tok-a');
    let revision = 1;
    const fetchMock = stubFetchRoutes(() => infoResponse(
      revision === 1 ? lic({ modules: ['cmdb', 'dcim'], policy_revision: 1 }) : lic({ modules: ['cmdb'], policy_revision: 2 }),
    ));
    const { result } = await mount();
    expect(result.current.hasModule('dcim')).toBe(true);

    revision = 2;
    fireStorage(SYSTEM_LICENSE_REVISION_KEY);
    await waitFor(() => expect(result.current.systemInfo?.license?.policy_revision).toBe(2));
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(result.current.hasModule('dcim')).toBe(false);
    expect(result.current.hasModule('cmdb')).toBe(true);

    // Unrelated storage keys must not trigger a refetch.
    fireStorage('some_other_key');
    await act(async () => { await Promise.resolve(); });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('keeps usage_error distinct from a real 0 in the shared license state', async () => {
    stubFetchRoutes(() => infoResponse(lic({ usage_error: true, device_current: null, usage: null })));
    const broken = await mount();
    expect(broken.result.current.systemInfo?.license.usage_error).toBe(true);
    expect(broken.result.current.systemInfo?.license.device_current).toBeNull();
    broken.unmount();

    resetSystemInfoCache();
    stubFetchRoutes(() => infoResponse(lic({ usage_error: false, device_current: 0, usage: { max_devices: 0 } })));
    const real = await mount();
    expect(real.result.current.systemInfo?.license.usage_error).toBe(false);
    expect(real.result.current.systemInfo?.license.device_current).toBe(0);
  });
});

describe('PR06 LicensePanel usage_error display', () => {
  beforeEach(() => { localStorage.clear(); resetSystemInfoCache(); });
  afterEach(() => { cleanup(); resetSystemInfoCache(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  const quotaFields = {
    device_limit: 10, rack_limit: 10, site_limit: 10, odf_frame_limit: 10,
  };
  const renderPanel = (license: SystemLicenseInfo) => {
    stubFetchRoutes((url) => jsonResponse(url.includes('/api/system/license') ? { success: true, data: license } : sysInfo(license)));
    return render(<LicensePanel language="zh" resolvedTheme="light" currentRole="Administrator" />);
  };

  it('renders 读取失败 (not 0) for every quota when usage_error is true', async () => {
    renderPanel(lic({
      usage_error: true, policy_revision: 7, ...quotaFields,
      device_current: null, rack_current: null, site_current: null, odf_frame_current: null,
    }));
    expect((await screen.findAllByText('读取失败')).length).toBe(4);
    expect(screen.queryByText('0')).toBeNull();
    expect((await screen.findByTestId('license-policy-revision')).textContent).toContain('rev 7');
  });

  it('renders a real 0 as 0 and not as 读取失败 when usage is readable', async () => {
    renderPanel(lic({
      usage_error: false, ...quotaFields,
      device_current: 0, rack_current: 0, site_current: 0, odf_frame_current: 0,
    }));
    await waitFor(() => expect(screen.getAllByText('0').length).toBe(4));
    expect(screen.queryByText('读取失败')).toBeNull();
  });
});

describe('PR06 DCIM DevicePortMatrix monitoring silence', () => {
  beforeEach(() => { localStorage.clear(); resetSystemInfoCache(); });
  afterEach(() => { cleanup(); resetSystemInfoCache(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  it('skips all telemetry/SNMP fetches when monitoring module is unlicensed', async () => {
    const fetchMock = stubFetchRoutes((url) => {
      if (url.includes('/api/system/info')) return infoResponse(lic({ modules: ['cmdb', 'dcim'] }));
      return jsonResponse({ unexpected: true }, 500);
    });
    render(<DevicePortMatrix deviceId="dev-1" deviceName="core-sw-01" zh />);
    expect(await screen.findByText(/监控模块未授权/)).toBeTruthy();
    const calledUrls = fetchMock.mock.calls.map(([input]) => String(input));
    expect(calledUrls.every((u) => u.includes('/api/system/info'))).toBe(true);
  });
});

describe('PR06 Codex remediation: A06, A08, A10, A12', () => {
  beforeEach(() => {
    localStorage.clear();
    resetSystemInfoCache();
  });
  afterEach(() => {
    vi.useRealTimers();
    cleanup();
    resetSystemInfoCache();
    localStorage.clear();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it('A06: ledger-only mode allows empty management_ip while legacy mode requires it', () => {
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'server', asset_tag: 'SRV-NOIP-1', management_ip: '' },
        { requireManagementIp: false },
      ),
    ).toEqual([]);
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'network_device', asset_tag: 'SW-NOIP-1', management_ip: '' },
        { requireManagementIp: false },
      ),
    ).toEqual([]);
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'network_device', asset_tag: '', management_ip: '' },
        { requireManagementIp: false },
      ),
    ).toEqual(['asset_tag']);
    expect(
      getMissingAssetRequiredFields(
        { asset_type: 'network_device', asset_tag: 'SW-LEG-1', management_ip: '' },
        { requireManagementIp: true },
      ),
    ).toEqual(['management_ip']);
  });

  it('A10: RackDeviceTooltip makes 0 monitoring or device-list requests with empty cache under [cmdb, dcim]', async () => {
    const fetchMock = stubFetchRoutes((url) => {
      if (url.includes('/api/system/info')) {
        return infoResponse(lic({ modules: ['cmdb', 'dcim'] }));
      }
      return jsonResponse({ unexpected: url }, 500);
    });

    const sampleDevice: RackDeviceVM = {
      id: 'rd-1',
      rackId: 'rack-1',
      name: 'core-sw-01',
      assetId: 'asset-1',
      networkDeviceId: 'dev-1',
      deviceTypeId: 'dt-1',
      vendor: 'Cisco',
      model: 'C9300-48P',
      role: 'switch',
      startU: 10,
      heightU: 1,
      endU: 10,
      face: 'front',
      mountKind: 'u_mount',
      isFullDepth: true,
      serialNumber: 'SN-TEST-001',
      lifecycleStatus: 'production',
      healthStatus: 'healthy',
      metrics: {
        ratedPowerWatts: 350,
        powerSource: 'RATED',
      },
      dataQuality: { valid: true, issues: [] },
      coordinates: { centerY: 1, height: 0.044, depth: 0.7, centerZ: 0, width: 0.48 },
    };

    render(
      <RackDeviceTooltip
        device={sampleDevice}
        onOpenDetail={vi.fn()}
        zh
      />,
    );

    expect(await screen.findByText('静态台账')).toBeTruthy();
    expect(screen.getByText(/当前未启用监控模块/)).toBeTruthy();
    expect(screen.queryByText(/UP/)).toBeNull();

    // Flush microtasks to make sure no delayed telemetry/device-list fetch fires
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });

    const calledUrls = fetchMock.mock.calls.map(([input]) => String(input));
    expect(calledUrls.every((u) => u.includes('/api/system/info'))).toBe(true);
    expect(
      calledUrls.some(
        (u) =>
          u.includes('/api/monitoring') ||
          u.includes('/api/devices') ||
          u.includes('/api/snmp') ||
          u.includes('/interfaces'),
      ),
    ).toBe(false);
  });

  it('A08: StaticPortImportModal submits single port to /api/odf/static-ports and bulk CSV to /api/odf/static-ports/import', async () => {
    const requests: Array<{ url: string; method: string; body: Record<string, unknown> }> = [];
    stubFetchRoutes((url, init) => {
      const method = String(init?.method || 'GET').toUpperCase();
      const body = init?.body ? JSON.parse(String(init.body)) : {};
      requests.push({ url, method, body });
      if (url.endsWith('/api/odf/static-ports') && method === 'POST') {
        return jsonResponse({
          success: true,
          data: {
            id: 'if-static-1',
            device_id: body.device_id,
            interface_name: body.interface_name,
            action: 'created',
          },
        }, 201);
      }
      if (url.endsWith('/api/odf/static-ports/import') && method === 'POST') {
        return jsonResponse({
          success: true,
          data: {
            items: [
              { id: 'if-csv-1', device_id: 'dev-noip-1', interface_name: 'GE1/0/2', action: 'created' },
            ],
            total: 1,
            created_count: 1,
            updated_count: 0,
          },
        });
      }
      return jsonResponse({ unexpected: url }, 404);
    });

    const onSuccess = vi.fn();
    render(
      <StaticPortImportModal
        open
        devices={[{ id: 'dev-noip-1', hostname: 'leaf-noip-01', ip_address: '', vendor: 'Huawei', model: 'CE6865' }]}
        onSearchRemoteDevices={async () => []}
        onClose={vi.fn()}
        onSuccess={onSuccess}
        zh
      />,
    );

    // 1) Select no-IP device in SearchableDevicePicker and submit single static port
    const pickerInput = screen.getByPlaceholderText(/搜索设备名/);
    fireEvent.focus(pickerInput);
    const option = await screen.findByText('leaf-noip-01');
    fireEvent.mouseDown(option);
    fireEvent.click(option);

    const ifInput = screen.getByPlaceholderText(/GE1\/0\/1/);
    fireEvent.change(ifInput, { target: { value: 'GE1/0/1' } });

    const submitSingle = screen.getByRole('button', { name: '登记静态端口' });
    fireEvent.click(submitSingle);

    await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(1));
    expect(requests.length).toBe(1);
    expect(requests[0].url).toContain('/api/odf/static-ports');
    expect(requests[0].method).toBe('POST');
    expect(requests[0].body.device_id).toBe('dev-noip-1');
    expect(requests[0].body.interface_name).toBe('GE1/0/1');

    // 2) Switch to Bulk CSV Import tab and submit CSV rows
    fireEvent.click(screen.getByRole('button', { name: '批量 CSV 导入' }));
    const textarea = screen.getByRole('textbox');
    fireEvent.change(textarea, {
      target: { value: 'device_id,interface_name,port_type,speed_mbps,description\ndev-noip-1,GE1/0/2,fiber,1000,Uplink' },
    });
    fireEvent.click(screen.getByRole('button', { name: '批量导入' }));

    await waitFor(() => expect(onSuccess).toHaveBeenCalledTimes(2));
    expect(requests.length).toBe(2);
    expect(requests[1].url).toContain('/api/odf/static-ports/import');
    expect(requests[1].method).toBe('POST');
    expect(String(requests[1].body.csv_content)).toContain('dev-noip-1,GE1/0/2');
    expect(await screen.findByText(/原子导入成功：共 1 条/)).toBeTruthy();
  });

  it('A12: background 15s poll automatically converges UI after server-side policy downgrade', async () => {
    vi.useFakeTimers();
    localStorage.setItem('netops_token', 'tok-poll');
    let rev = 1;
    const fetchMock = stubFetchRoutes(() =>
      infoResponse(
        rev === 1
          ? lic({ modules: ['cmdb', 'dcim'], policy_revision: 1 })
          : lic({ modules: ['cmdb'], pending_modules: ['dcim'], policy_revision: 2, effective_state: 'paused_dcim' }),
      ),
    );

    const { result, unmount } = renderHook(() => useSystem());
    await act(async () => {
      await Promise.resolve();
      await Promise.resolve();
    });
    expect(result.current.loading).toBe(false);
    expect(result.current.hasModule('dcim')).toBe(true);
    expect(fetchMock).toHaveBeenCalledTimes(1);

    // Server downgrades/pauses dcim out-of-band
    rev = 2;
    await act(async () => {
      await vi.advanceTimersByTimeAsync(15_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    expect(result.current.systemInfo?.license.policy_revision).toBe(2);
    expect(result.current.hasModule('dcim')).toBe(false);
    expect(result.current.hasModule('cmdb')).toBe(true);

    // Unmount stops background polling cleanly (no more fetches after another 30s)
    unmount();
    await act(async () => {
      await vi.advanceTimersByTimeAsync(30_000);
    });
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('classifies /assets/nsot and /nsot under the ipam paid module', () => {
    expect(resolveRoutePaidModule('/assets/nsot')).toBe('ipam');
    expect(resolveRouteModule('/assets/nsot')).toBe('ipam');
    expect(resolveRoutePaidModule('/nsot')).toBe('ipam');
    expect(resolveRouteModule('/nsot')).toBe('ipam');
  });
});
