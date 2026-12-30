import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import HomePage from './HomePage';
import { resetSystemInfoCache } from '../hooks/useSystem';
import { jsonResponse, stubFetchRoutes } from '../test/http';

const deviceSummary = { total: 10, online: 7, offline: 2, pending: 1, unknown: 0, by_platform: [], sites: [{ site_id: 'site-a', site_name: 'WH-DC-01', device_count: 10 }], scope: { site_id: 'all', kind: 'all_authorized_sites' }, as_of: '2026-12-03T03:00:00+00:00' };
const alertSummary = { open_count: 3, critical_open: 1, major_open: 1, warning_open: 0, scope: { site_id: 'all', kind: 'all_authorized_sites' }, as_of: '2026-12-03T03:00:00+00:00' };
const workOrderSummary = { success: true, data: { my_todo_count: 2, group_todo_count: 1 }, as_of: '2026-12-03T03:00:00+00:00' };
const driftSummary = { status: 'ready', drifted: 4, errors: 0, as_of: '2026-12-03T02:59:00+00:00' };
const backupSummary = { status: 'ready', failed_devices: 5, run_id: 'batch-1', as_of: '2026-12-03T02:58:00+00:00' };
const automationSummary = { status: 'ready', failed_count: 2, window_hours: 24, as_of: '2026-12-03T02:57:00+00:00' };
const platformSnapshot = { status: 'healthy', metrics_available: true, cpu_percent: 0, memory_percent: 50, disk_percent: 20, updated_at: new Date().toISOString() };
const fullSystemInfo = {
  version: '1.11.1',
  edition: 'Enterprise',
  build_date: '2026-12-22',
  project_name: 'Nexora',
  system_name: 'Nexora',
  license: {
    valid: true,
    tier: 'commercial',
    effective_state: 'active',
    customer_id: 'test',
    edition: 'Enterprise',
    expiration_date: null,
    current_version: '1.11.1',
    modules: ['cmdb', 'monitoring', 'config_basic', 'terminal_basic', 'dcim', 'ai', 'ipam', 'topology', 'automation', 'pam', 'enterprise'],
  },
};
const DEFAULT_ROUTES: Record<string, unknown> = {
  '/api/system/info': fullSystemInfo,
  '/api/devices/summary': deviceSummary, '/api/alerts/summary': alertSummary,
  '/api/change-orders/summary': workOrderSummary, '/api/config-drift/summary': driftSummary,
  '/api/configs/backup-failures-summary': backupSummary, '/api/playbooks/summary': automationSummary,
  '/api/health/resources': platformSnapshot,
};

const renderHome = (overrides: Record<string, unknown> = {}) => {
  const navigate = vi.fn();
  render(<HomePage language="zh" navigate={navigate} userRole="Administrator" currentUser={{ id: 'admin-1', username: 'admin', role: 'Administrator' } as any} isAuthenticated autoRefreshEnabled={false} hostResources={platformSnapshot as any} {...overrides} />);
  return navigate;
};

describe('HomePage P0 operations portal', () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    resetSystemInfoCache();
    fetchMock = stubFetchRoutes((_url, _init, parsed) => parsed.pathname in DEFAULT_ROUTES
      ? jsonResponse(DEFAULT_ROUTES[parsed.pathname])
      : jsonResponse({}, 404));
  });
  afterEach(() => { cleanup(); resetSystemInfoCache(); vi.unstubAllGlobals(); });

  it('renders the compact four-area layout with logical-device status counts and all six shortcuts', async () => {
    renderHome();
    await screen.findByText('7 在线 / 10 纳管');
    for (const text of ['设备在线率', '另有 1 台状态未知', '严重 1 · 重要 1 · 提醒 0', '我的待办', '团队待办 1', '平台状态', '漂移 4 台 · 备份失败 5 台', '自动化任务失败', '待审批变更工单', '快速登录', '添加设备', '查看告警', '配置差异', '智能排障']) {
      expect(screen.getByText(text)).toBeTruthy();
    }
    expect(screen.getAllByText('实时监控').length).toBeGreaterThan(0);
    expect(screen.getByText('CPU 使用率')).toBeTruthy();
    expect(screen.getByText('70.00')).toBeTruthy();
    expect(screen.queryByText(/100%/)).toBeNull();
  });

  it('keeps other sections usable when one source fails and shows the failed source as unavailable', async () => {
    fetchMock = stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/alerts/summary') return jsonResponse({}, 503);
      return parsed.pathname in DEFAULT_ROUTES ? jsonResponse(DEFAULT_ROUTES[parsed.pathname]) : jsonResponse({}, 404);
    });
    renderHome();
    await screen.findByText('7 在线 / 10 纳管');
    expect(screen.getAllByText('数据源暂不可用').length).toBeGreaterThan(0);
    expect(await screen.findByText('漂移 4 台 · 备份失败 5 台')).toBeTruthy();
  });

  it('shows the device metrics while the backup summary is still pending', async () => {
    let finishBackup!: (value: Response) => void;
    const pendingBackup = new Promise<Response>((resolve) => { finishBackup = resolve; });
    fetchMock = stubFetchRoutes((url, _init, parsed) => {
      if (url.startsWith('/api/configs/backup-failures-summary')) return pendingBackup;
      return parsed.pathname in DEFAULT_ROUTES ? jsonResponse(DEFAULT_ROUTES[parsed.pathname]) : jsonResponse({}, 404);
    });
    renderHome();
    expect(await screen.findByText('7 在线 / 10 纳管')).toBeTruthy();
    expect(screen.queryByText('漂移 4 台 · 备份失败 5 台')).toBeNull();
    finishBackup(jsonResponse(backupSummary));
    expect(await screen.findByText('漂移 4 台 · 备份失败 5 台')).toBeTruthy();
  });

  it('shows a reason when a successful response omits an alert count or its update time', async () => {
    fetchMock = stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/alerts/summary') return jsonResponse({ critical_open: 1 });
      if (parsed.pathname === '/api/health/resources') return jsonResponse({}, 404);
      return parsed.pathname in DEFAULT_ROUTES ? jsonResponse(DEFAULT_ROUTES[parsed.pathname]) : jsonResponse({}, 404);
    });
    renderHome();
    expect((await screen.findAllByText('告警统计不完整')).length).toBeGreaterThan(0);
    expect(screen.getByText('更新时间未知')).toBeTruthy();
    expect(screen.getAllByText('—')[0]).toBeTruthy();
  });

  it('sends selected site scope to site metrics and carries that site into alert drilldown', async () => {
    const navigate = renderHome();
    await screen.findByText('7 在线 / 10 纳管');
    fireEvent.change(screen.getByRole('combobox', { name: '站点范围' }), { target: { value: 'site-a' } });
    await waitFor(() => {
      for (const path of ['/api/alerts/summary', '/api/devices/summary']) {
        expect(fetchMock.mock.calls.some(([input]) => {
          const url = new URL(String(input), window.location.origin);
          return url.pathname === path && url.searchParams.get('site_id') === 'site-a';
        })).toBe(true);
      }
    });
    await screen.findByText('7 在线 / 10 纳管');
    expect(screen.getByRole('button', {name: '查看活动告警'})).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: /查看活动告警/ }));
    expect(navigate).toHaveBeenCalledWith('/alerts/desk?status=unresolved&site_id=site-a');
    fireEvent.click(screen.getByRole('button', { name: '查看离线设备' }));
    expect(navigate).toHaveBeenCalledWith('/assets/network-devices?status=offline&site_id=site-a&site_name=WH-DC-01');
  });

  it('routes every todo action to its filtered business page', async () => {
    const navigate = renderHome();
    await screen.findByText('漂移 4 台 · 备份失败 5 台');
    ['查看离线设备', '查看活动告警', '查看配置漂移', '查看备份失败', '查看失败作业', '个人待办', '团队待办'].forEach((label) => fireEvent.click(screen.getByRole('button', { name: label })));
    expect(navigate.mock.calls.map(([path]) => path)).toEqual([
      '/assets/network-devices?status=offline&site_id=all', '/alerts/desk?status=unresolved',
      '/config/drift?site_id=all', '/config/backup?run_id=batch-1&status=failed',
      '/automation/history?source=playbook&status=failed&window_hours=24',
      '/change-orders/my-todo', '/change-orders/group-todo',
    ]);
  });

  it('preserves all module routes and the six existing shortcut routes', async () => {
    const navigate = renderHome();
    await screen.findByText('7 在线 / 10 纳管');
    const shortcutArea = within(screen.getByRole('region', { name: '待处理与快捷入口' }));

    const clicks: Array<['shortcuts' | 'modules', string, string]> = [
      ['shortcuts', '快速登录', '/access/workspace'], ['shortcuts', '添加设备', '/assets/dashboard'],
      ['shortcuts', '实时监控', '/monitor/overview'], ['shortcuts', '查看告警', '/alerts/desk'],
      ['shortcuts', '配置差异', '/config/diff'], ['shortcuts', '智能排障', '/ai/center'],
      ['modules', '操作工作台', '/access/workspace'], ['modules', '实时监控', '/monitor/overview'],
      ['modules', '告警管理', '/alerts/desk'], ['modules', '自动化', '/automation/quick-ops'],
      ['modules', '资产与配置', '/assets/dashboard'], ['modules', 'CMDB 基础数据', '/cmdb/credentials'],
      ['modules', 'IPAM 地址管理', '/ipam/ips'], ['modules', '资源总览', '/dcim/overview'],
      ['modules', '机房管理', '/dcim/rooms'], ['modules', '机柜管理', '/dcim/racks'],
      ['modules', '光配管理', '/dcim/odf'], ['modules', '配置管理', '/config/backup'],
      ['modules', '工单管理', '/change-orders/all'], ['modules', '容量与报表', '/capacity/analysis'],
      ['modules', 'AI 中心', '/ai/center'], ['modules', '平台管理', '/management/audit'],
    ];
    clicks.forEach(([area, label]) => {
      if (area === 'modules') fireEvent.click(shortcutArea.getByRole('button', {name:'全部应用'}));
      const section = area === 'modules' ? within(screen.getByRole('region', { name: '全部功能' })) : shortcutArea;
      fireEvent.click(section.getByRole('button', { name: label }));
    });
    expect(navigate.mock.calls.map(([path]) => path)).toEqual(clicks.map(([, , path]) => path));
  });

  it('shows stale platform health as unknown and does not request it for a non-admin', async () => {
    const stale = { ...platformSnapshot, updated_at: '2020-01-01T00:00:00Z' };
    fetchMock = stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/health/resources') return jsonResponse(stale);
      return parsed.pathname in DEFAULT_ROUTES ? jsonResponse(DEFAULT_ROUTES[parsed.pathname]) : jsonResponse({}, 404);
    });
    renderHome({ hostResources: stale as any });
    await screen.findByText('健康采样已过期');
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
    cleanup();
    fetchMock.mockClear();
    renderHome({ userRole: 'Viewer', currentUser: { id: 'viewer-1', username: 'viewer', role: 'Viewer' } as any });
    await screen.findByText('7 在线 / 10 纳管');
    expect(screen.queryByText('平台状态')).toBeNull();
    expect(fetchMock.mock.calls.some(([input]) => String(input).startsWith('/api/health/resources'))).toBe(false);
  });

  it('keeps an unrecognized platform health status unknown', async () => {
    renderHome({ hostResources: { ...platformSnapshot, status: 'unknown' } as any });
    await screen.findByText('7 在线 / 10 纳管');
    expect(screen.queryByText('正常')).toBeNull();
    expect(screen.getByText('平台健康状态未知')).toBeTruthy();
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
  });

  it('does not show platform health as normal when CPU sampling is missing', async () => {
    renderHome({ hostResources: { ...platformSnapshot, cpu_percent: null } as any });
    await screen.findByText('健康指标不可用');
    expect(screen.queryByText('正常')).toBeNull();
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
  });

  it('shows a valid zero CPU sample without adding CPU detail back to the home page', async () => {
    renderHome();
    await screen.findByText('7 在线 / 10 纳管');
    expect(screen.getByText('正常')).toBeTruthy();
    expect(screen.queryByText('0%')).toBeNull();
  });

  it('renders Asset + DCIM hub with zero monitoring/alert/config/playbook/health requests when monitoring is unlicensed', async () => {
    resetSystemInfoCache();
    const pilotInfo = {
      ...fullSystemInfo,
      edition: 'Standard',
      license: {
        ...fullSystemInfo.license,
        edition: 'Standard',
        policy_version: 2,
        policy_revision: 3,
        modules: ['cmdb', 'dcim'],
      },
    };
    fetchMock = stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/system/info') return jsonResponse(pilotInfo);
      if (parsed.pathname === '/api/assets/summary') {
        return jsonResponse({ total: 14, by_type: { network_device: 6, server: 8, dumb_device: 0 } });
      }
      if (parsed.pathname === '/api/dcim/overview/summary') {
        return jsonResponse({
          data: {
            counts: { sites: 2, rooms: 3, racks: 12, mounted_devices: 10 },
            u_capacity: { used_u: 120, total_u: 504, utilization_pct: 23.8 },
            odf: { frames: 4, total_ports: 192, occupied_ports: 64 },
          },
        });
      }
      return jsonResponse({}, 404);
    });
    renderHome();
    await screen.findByText('资产与基础设施工作台');
    await screen.findByText('网络设备 6 · 服务器 8');
    await screen.findByText('已占纤芯 64 / 192');
    const calledPaths = fetchMock.mock.calls.map(([input]) => new URL(String(input), window.location.origin).pathname);
    for (const forbidden of [
      '/api/devices/summary',
      '/api/alerts/summary',
      '/api/change-orders/summary',
      '/api/config-drift/summary',
      '/api/configs/backup-failures-summary',
      '/api/playbooks/summary',
      '/api/health/resources',
    ]) {
      expect(calledPaths).not.toContain(forbidden);
    }
  });

  it('hides infrastructure group and disabled module todo/stat cards when monitoring is enabled but dcim/automation/config/enterprise are paused', async () => {
    const partialInfo = {
      ...fullSystemInfo,
      license: {
        ...fullSystemInfo.license,
        edition: 'Enterprise',
        policy_version: 2,
        policy_revision: 7,
        effective_state: 'paused_dcim',
        modules: ['cmdb', 'monitoring', 'terminal_basic'],
      },
    };
    fetchMock = stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/system/info') return jsonResponse(partialInfo);
      if (parsed.pathname === '/api/devices/summary') return jsonResponse({ total: 10, online: 9, offline: 1, pending: 0, unknown: 0, sites: [] });
      if (parsed.pathname === '/api/alerts/summary') return jsonResponse({ open_count: 2, critical_open: 1, major_open: 1, warning_open: 0 });
      return jsonResponse({}, 404);
    });
    renderHome();
    await screen.findByText('9 在线 / 10 纳管');
    expect(screen.queryByText('基础设施')).toBeNull();
    expect(screen.queryByText('资源总览')).toBeNull();
    expect(screen.queryByText('机房管理')).toBeNull();
    expect(screen.queryByText('机柜管理')).toBeNull();
    expect(screen.queryByText('光配管理')).toBeNull();
    expect(screen.queryByText('自动化任务失败')).toBeNull();
    expect(screen.queryByText('配置漂移')).toBeNull();
    expect(screen.queryByText('待审批变更工单')).toBeNull();
    expect(screen.queryByText('我的待办')).toBeNull();
  });

  it('keeps header timestamp fresh, shows backup failures concisely, and leaves drift todo clickable when drift has no cached scan yet', async () => {
    fetchMock = stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/config-drift/summary') {
        return jsonResponse({ status: 'unavailable', drifted: null, errors: null, as_of: null, reason: '尚无已缓存的配置漂移扫描结果' });
      }
      return parsed.pathname in DEFAULT_ROUTES ? jsonResponse(DEFAULT_ROUTES[parsed.pathname]) : jsonResponse({}, 404);
    });
    const navigate = renderHome();
    await screen.findByText('未扫描 · 备份失败 5 台');
    expect(screen.queryByText('更新时间未知')).toBeNull();
    expect(screen.getByText(/刷新于/)).toBeTruthy();
    const driftBtn = screen.getByRole('button', { name: '查看配置漂移' });
    expect((driftBtn as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(driftBtn);
    expect(navigate).toHaveBeenCalledWith('/config/drift?site_id=all');
  });

  it('fails closed on uncollected device CPU (no fake 0%) and requests offline_first device sorting', async () => {
    fetchMock = stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/devices') {
        return jsonResponse({
          items: [
            { id: 'd1', hostname: 'sw-online-uncollected', ip_address: '10.0.0.1', status: 'online', cpu_usage: 0, health_metrics_available: false, collection_status: 'failed' },
            { id: 'd2', hostname: 'sw-offline', ip_address: '10.0.0.2', status: 'offline', cpu_usage: 0, health_metrics_available: false, collection_status: 'failed' },
            { id: 'd3', hostname: 'sw-online-verified-zero', ip_address: '10.0.0.3', status: 'online', cpu_usage: 0, health_metrics_available: true, collection_status: 'healthy' },
          ],
        });
      }
      return parsed.pathname in DEFAULT_ROUTES ? jsonResponse(DEFAULT_ROUTES[parsed.pathname]) : jsonResponse({}, 404);
    });
    renderHome();
    await screen.findByText('sw-offline');
    expect(fetchMock.mock.calls.some(([input]) => {
      const url = new URL(String(input), window.location.origin);
      return url.pathname === '/api/devices' && url.searchParams.get('sort_key') === 'offline_first';
    })).toBe(true);
    const rows = [
      screen.getByText('sw-offline').closest('button'),
      screen.getByText('sw-online-uncollected').closest('button'),
      screen.getByText('sw-online-verified-zero').closest('button'),
    ];
    expect(rows[0]?.textContent).not.toContain('0%');
    expect(rows[1]?.textContent).not.toContain('0%');
    expect(rows[2]?.textContent).toContain('0%');
  });
});
