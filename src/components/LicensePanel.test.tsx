import React from 'react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import { render, screen, fireEvent, waitFor, cleanup } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { resolveRoutePaidModule } from '../domain/licenseModules';
import { getRouteContext } from '../utils/routeContext';
import LicensePanel from './LicensePanel';
import LicenseManagementPage from '../pages/LicenseManagementPage';
import LicenseModuleGuard from './LicenseModuleGuard';
import { resetSystemInfoCache } from '../hooks/useSystem';
import { jsonResponse, stubFetchRoutes } from '../test/http';

const sysInfo = (edition: string, license: Record<string, unknown>) => ({
  version: '1.10.0', edition, build_date: '2026-12-22', project_name: 'Nexora', system_name: 'Nexora', license,
});
const makeLic = (overrides: Record<string, unknown> = {}) => ({
  valid: true, tier: 'trial', trial_active: true, trial_expired: false, days_remaining: 6,
  license_id: 'NX-TRIAL-30D', customer_id: '30-Day Free Trial', company: '30-Day Free Trial', edition: 'Trial',
  expiration_date: '2026-12-29T00:00:00Z', expire_at: '2026-12-29T00:00:00Z', trial_expires_at: '2026-12-29T00:00:00Z',
  current_version: '1.10.0', machine_id: 'NXM-TESTFINGERPRINT001',
  modules: ['cmdb', 'monitoring', 'config_basic', 'terminal_basic', 'dcim', 'ai', 'ipam', 'topology', 'automation', 'pam', 'enterprise'],
  device_limit: null, device_current: 12, site_limit: null, site_current: 3, rack_limit: null, rack_current: 11,
  odf_frame_limit: null, odf_frame_current: 2, ...overrides,
});

describe('licenseModules route mapping', () => {
  it('maps /management/license to the dedicated license management tab', () => {
    expect(getRouteContext('/management/license').activeTab).toBe('license');
    expect(resolveRoutePaidModule('/management/license')).toBeNull();
  });

  it('keeps Base Free routes unlocked and maps Paid routes to exact modules', () => {
    const cases: Array<[string, string | null]> = [
      ['/monitor/overview', null], ['/monitor/dashboards', null], ['/alerts/desk', null],
      ['/assets/network-devices', null], ['/cmdb/sites', null], ['/config/backup', null],
      ['/config/diff', null], ['/access/workspace', null], ['/tickets', null],
      ['/dcim/racks', 'dcim'], ['/dcim/odf', 'dcim'], ['/elevation', 'dcim'], ['/ai/copilot', 'ai'],
      ['/ipam/ips', 'ipam'], ['/monitor/topology', 'topology'], ['/monitor/circuits', 'topology'],
      ['/automation/quick-ops', 'automation'], ['/config/schedule', 'automation'],
      ['/access/pam-audit', 'pam'], ['/management/credentials', 'pam'],
      ['/change-orders/all', 'enterprise'], ['/business/workbench', 'enterprise'],
      ['/monitor/telemetry-management/onboarding', 'enterprise'],
    ];
    for (const [route, expected] of cases) expect(resolveRoutePaidModule(route)).toBe(expected);
  });
});

describe('LicensePanel and LicenseModuleGuard', () => {
  beforeEach(() => { resetSystemInfoCache(); });
  afterEach(() => { cleanup(); vi.restoreAllMocks(); resetSystemInfoCache(); });

  it('renders read-only license summary, HTTP-safe machine ID copy, and links to /management/license without duplicate activation form', async () => {
    const trialLic = makeLic({ company: 'Acme DC', edition: 'Trial' });
    const fetchMock = stubFetchRoutes((url) => {
      if (url.includes('/api/system/license')) return jsonResponse({ success: true, data: trialLic });
      return jsonResponse(sysInfo('Trial', trialLic));
    });
    const originalClipboard = navigator.clipboard;
    const originalExecCommand = document.execCommand;
    Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
    const execCommandMock = vi.fn(() => true);
    Object.defineProperty(document, 'execCommand', { value: execCommandMock, configurable: true });
    try {
      render(<LicensePanel language="zh" resolvedTheme="light" currentRole="Administrator" />);
      expect(await screen.findByText(/30 天全功能免费试用中/)).toBeTruthy();
      expect(screen.getByText('NXM-TESTFINGERPRINT001')).toBeTruthy();
      expect(screen.queryByPlaceholderText(/nexora-license-v1/)).toBeNull();
      expect(screen.queryByRole('button', { name: /验证并激活授权/ })).toBeNull();
      const link = screen.getByRole('link', { name: /前往授权管理页面/ });
      expect(link.getAttribute('href')).toBe('/management/license');
      fireEvent.click(screen.getByRole('button', { name: /复制/ }));
      expect(execCommandMock).toHaveBeenCalledWith('copy');
      expect(await screen.findByText(/已复制/)).toBeTruthy();
      expect(fetchMock.mock.calls.some(([url]) => String(url).includes('/api/system/license/activate'))).toBe(false);
    } finally {
      Object.defineProperty(navigator, 'clipboard', { value: originalClipboard, configurable: true });
      Object.defineProperty(document, 'execCommand', { value: originalExecCommand, configurable: true });
    }
  });

  it('blocks locked paid route and renders Base route in Free degraded mode', async () => {
    stubFetchRoutes(() => jsonResponse(sysInfo('Basic', {
      valid: false, tier: 'free', degraded_to_free: true, trial_expired: true, error_code: 'LICENSE_TRIAL_EXPIRED',
      customer_id: null, edition: 'Basic', expiration_date: null, current_version: '1.10.0', machine_id: 'NXM-FREEHOST001',
      modules: ['cmdb', 'monitoring', 'config_basic', 'terminal_basic'], device_limit: 50,
    })));
    render(<MemoryRouter initialEntries={['/dcim/racks']}><LicenseModuleGuard language="zh"><div>DCIM_SECRET_CONTENT</div></LicenseModuleGuard></MemoryRouter>);
    await waitFor(() => expect(screen.getByText(/基础设施管理 \(DCIM\) 未授权/)).toBeTruthy());
    expect(screen.queryByText('DCIM_SECRET_CONTENT')).toBeNull();
    cleanup();
    render(<MemoryRouter initialEntries={['/config/backup']}><LicenseModuleGuard language="zh"><div>FREE_BASE_CONFIG_BACKUP</div></LicenseModuleGuard></MemoryRouter>);
    expect(await screen.findByText('FREE_BASE_CONFIG_BACKUP')).toBeTruthy();
  });

  it('renders dedicated LicenseManagementPage with machine fingerprint and entitlements', async () => {
    const licPayload = makeLic({
      tier: 'commercial', license_id: 'NX-PAGE-001', company: 'Shanghai DC', edition: 'Enterprise',
      expire_at: '2027-12-22T00:00:00Z', days_remaining: 365, machine_id: 'NXM-DEDICATEDPAGE999',
      modules: ['cmdb', 'monitoring', 'config_basic', 'terminal_basic', 'dcim'],
      device_current: 21, site_current: 5, site_limit: 10, rack_limit: 100, odf_frame_limit: 20,
    });
    stubFetchRoutes((url) => jsonResponse(url.includes('/api/system/license') ? { success: true, data: licPayload } : sysInfo('Enterprise', licPayload)));
    render(<LicenseManagementPage language="zh" currentUser={{ role: 'Administrator', username: 'admin' }} />);
    expect(await screen.findByText('NXM-DEDICATEDPAGE999')).toBeTruthy();
    expect(screen.getByText('Shanghai DC')).toBeTruthy();
    expect(screen.getByText(/一键复制本机机器码/)).toBeTruthy();
  });

  it('uses unified v2 module list with checkbox-first password modal confirmation', async () => {
    const v2Initial = makeLic({
      tier: 'commercial', trial_active: false, license_id: 'NX-V2-001', company: 'Pilot Corp', edition: 'Enterprise',
      policy_version: 2, policy_revision: 7, effective_state: 'paused_dcim', deployment_id: 'dep-pilot-001', issue_seq: 1798283680,
      purchased_modules: ['cmdb', 'monitoring', 'config_basic', 'terminal_basic', 'dcim', 'ai', 'enterprise'],
      modules: ['cmdb', 'monitoring', 'config_basic', 'terminal_basic', 'enterprise'],
      pending_modules: ['dcim', 'ai'], admin_paused_modules: ['dcim', 'ai'],
    });
    const v2After = { ...v2Initial, policy_revision: 8, effective_state: 'active', modules: ['cmdb', 'monitoring', 'config_basic', 'terminal_basic', 'enterprise', 'dcim'], pending_modules: ['ai'], admin_paused_modules: ['ai'] };
    const fetchMock = stubFetchRoutes((url, init) => {
      if (url.includes('/api/system/license/modules') && init?.method === 'POST') return jsonResponse({ success: true, data: v2After });
      if (url.includes('/api/system/license')) return jsonResponse({ success: true, data: v2Initial });
      return jsonResponse(sysInfo('Enterprise', v2Initial));
    });
    render(<LicenseManagementPage language="zh" currentUser={{ role: 'Administrator', username: 'admin' }} />);
    await waitFor(() => expect(screen.getByTestId('module-badge-dcim').textContent).toBe('已停用'));
    expect(screen.queryByText(/基础免费模块永久开放/)).toBeNull();
    expect(screen.queryByText(/输入当前管理员密码/)).toBeNull();
    fireEvent.click(screen.getByRole('switch', { name: /基础设施管理 \(DCIM\)/ }));
    expect(screen.getByTestId('module-badge-dcim').textContent).toBe('已停用 → 启用');
    expect(screen.getByText(/待启用 1/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /保存变更 \(1\)/ }));
    expect(screen.getByText(/将启用（1）：/)).toBeTruthy();
    fireEvent.change(screen.getByPlaceholderText('输入当前管理员密码'), { target: { value: 'admin-secret' } });
    fireEvent.click(screen.getByRole('button', { name: '确认提交' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      '/api/system/license/modules',
      expect.objectContaining({
        method: 'POST',
        body: JSON.stringify({ module: 'dcim', enabled: true, current_password: 'admin-secret' }),
      }),
    ));
    expect(await screen.findByText(/已启用：基础设施管理 \(DCIM\)/)).toBeTruthy();
  });
});
