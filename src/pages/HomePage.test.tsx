import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import HomePage from './HomePage';

const deviceSummary = {
  total: 10,
  online: 7,
  offline: 2,
  pending: 1,
  unknown: 0,
  by_platform: [],
  sites: [{ site_id: 'site-a', site_name: 'WH-DC-01', device_count: 10 }],
  scope: { site_id: 'all', kind: 'all_authorized_sites' },
  as_of: '2026-12-03T03:00:00+00:00',
};

const alertSummary = {
  open_count: 3,
  critical_open: 1,
  major_open: 1,
  warning_open: 0,
  scope: { site_id: 'all', kind: 'all_authorized_sites' },
  as_of: '2026-12-03T03:00:00+00:00',
};

const workOrderSummary = {
  success: true,
  data: { my_todo_count: 2, group_todo_count: 1 },
  as_of: '2026-12-03T03:00:00+00:00',
};

const driftSummary = { status: 'ready', drifted: 4, errors: 0, as_of: '2026-12-03T02:59:00+00:00' };
const backupSummary = { status: 'ready', failed_devices: 5, run_id: 'batch-1', as_of: '2026-12-03T02:58:00+00:00' };
const automationSummary = { status: 'ready', failed_count: 2, window_hours: 24, as_of: '2026-12-03T02:57:00+00:00' };
const platformSnapshot = {
  status: 'healthy',
  metrics_available: true,
  cpu_percent: 0,
  memory_percent: 50,
  disk_percent: 20,
  updated_at: new Date().toISOString(),
};

const response = (payload: unknown, ok = true, status = 200) => ({
  ok,
  status,
  json: vi.fn().mockResolvedValue(payload),
}) as unknown as Response;

const renderHome = (overrides: Record<string, unknown> = {}) => {
  const navigate = vi.fn();
  render(
    <HomePage
      language="zh"
      navigate={navigate}
      userRole="Administrator"
      currentUser={{ id: 'admin-1', username: 'admin', role: 'Administrator' } as any}
      isAuthenticated
      autoRefreshEnabled={false}
      hostResources={platformSnapshot as any}
      {...overrides}
    />,
  );
  return navigate;
};

describe('HomePage P0 operations portal', () => {
  let fetchMock: ReturnType<typeof vi.fn<typeof fetch>>;

  beforeEach(() => {
    fetchMock = vi.fn<typeof fetch>().mockImplementation((input: RequestInfo | URL) => {
      const url = new URL(String(input), window.location.origin);
      if (url.pathname === '/api/devices/summary') return Promise.resolve(response(deviceSummary));
      if (url.pathname === '/api/alerts/summary') return Promise.resolve(response(alertSummary));
      if (url.pathname === '/api/change-orders/summary') return Promise.resolve(response(workOrderSummary));
      if (url.pathname === '/api/config-drift/summary') return Promise.resolve(response(driftSummary));
      if (url.pathname === '/api/configs/backup-failures-summary') return Promise.resolve(response(backupSummary));
      if (url.pathname === '/api/playbooks/summary') return Promise.resolve(response(automationSummary));
      if (url.pathname === '/api/health/resources') return Promise.resolve(response(platformSnapshot));
      return Promise.resolve(response({}, false, 404));
    });
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('renders the compact four-area layout with logical-device status counts and all six shortcuts', async () => {
    renderHome();

    await screen.findByText('在线 7 · 离线 2 · 未知 1');
    expect(screen.getByText('纳管设备')).toBeTruthy();
    expect(screen.getByText('活动告警')).toBeTruthy();
    expect(screen.getByText('严重 1 · 重要 1 · 提醒 0')).toBeTruthy();
    expect(screen.getByText('个人 2')).toBeTruthy();
    expect(screen.getByText('团队待办 1')).toBeTruthy();
    expect(screen.getByText('平台状态')).toBeTruthy();
    expect(screen.getByText('配置异常与备份失败')).toBeTruthy();
    expect(screen.getByText('自动化任务失败')).toBeTruthy();
    expect(screen.getByText('待审批变更工单')).toBeTruthy();
    expect(screen.getByText('快速登录')).toBeTruthy();
    expect(screen.getByText('添加设备')).toBeTruthy();
    expect(screen.getAllByText('实时监控').length).toBeGreaterThan(0);
    expect(screen.getByText('查看告警')).toBeTruthy();
    expect(screen.getByText('配置差异')).toBeTruthy();
    expect(screen.getByText('智能排障')).toBeTruthy();
    expect(screen.queryByText(/成功率|CPU 使用率|厂商与平台分布/)).toBeNull();
    expect(screen.queryByText(/100%/)).toBeNull();
  });

  it('keeps other sections usable when one source fails and shows the failed source as unavailable', async () => {
    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      const url = new URL(String(input), window.location.origin);
      if (url.pathname === '/api/alerts/summary') return Promise.resolve(response({}, false, 503));
      if (url.pathname === '/api/devices/summary') return Promise.resolve(response(deviceSummary));
      if (url.pathname === '/api/change-orders/summary') return Promise.resolve(response(workOrderSummary));
      if (url.pathname === '/api/config-drift/summary') return Promise.resolve(response(driftSummary));
      if (url.pathname === '/api/configs/backup-failures-summary') return Promise.resolve(response(backupSummary));
      if (url.pathname === '/api/playbooks/summary') return Promise.resolve(response(automationSummary));
      if (url.pathname === '/api/health/resources') return Promise.resolve(response(platformSnapshot));
      return Promise.resolve(response({}, false, 404));
    });

    renderHome();

    await screen.findByText('在线 7 · 离线 2 · 未知 1');
    expect(screen.getAllByText('数据源暂不可用').length).toBeGreaterThan(0);
    expect(await screen.findByText('漂移 4 台 · 备份失败 5 台')).toBeTruthy();
  });

  it('shows the device metrics while the backup summary is still pending', async () => {
    const fetchSource = fetchMock.getMockImplementation()!;
    let finishBackup!: (value: Response) => void;
    const pendingBackup = new Promise<Response>((resolve) => { finishBackup = resolve; });
    fetchMock.mockImplementation((input: RequestInfo | URL) =>
      String(input).startsWith('/api/configs/backup-failures-summary') ? pendingBackup : fetchSource(input),
    );

    renderHome();

    expect(await screen.findByText('在线 7 · 离线 2 · 未知 1')).toBeTruthy();
    expect(screen.queryByText('漂移 4 台 · 备份失败 5 台')).toBeNull();
    finishBackup(response(backupSummary));
    expect(await screen.findByText('漂移 4 台 · 备份失败 5 台')).toBeTruthy();
  });

  it('shows a reason when a successful response omits an alert count or its update time', async () => {
    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      const url = new URL(String(input), window.location.origin);
      if (url.pathname === '/api/alerts/summary') return Promise.resolve(response({ critical_open: 1 }));
      if (url.pathname === '/api/devices/summary') return Promise.resolve(response(deviceSummary));
      if (url.pathname === '/api/change-orders/summary') return Promise.resolve(response(workOrderSummary));
      if (url.pathname === '/api/config-drift/summary') return Promise.resolve(response(driftSummary));
      if (url.pathname === '/api/configs/backup-failures-summary') return Promise.resolve(response(backupSummary));
      if (url.pathname === '/api/playbooks/summary') return Promise.resolve(response(automationSummary));
      return Promise.resolve(response({}, false, 404));
    });

    renderHome();

    expect((await screen.findAllByText('告警统计不完整')).length).toBeGreaterThan(0);
    expect(screen.getByText('更新时间未知')).toBeTruthy();
    expect(screen.getByText('—')).toBeTruthy();
  });

  it('sends selected site scope to site metrics and carries that site into alert drilldown', async () => {
    const navigate = renderHome();
    await screen.findByText('在线 7 · 离线 2 · 未知 1');

    fireEvent.change(screen.getByRole('combobox', { name: '站点范围' }), { target: { value: 'site-a' } });
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([input]) => {
        const url = new URL(String(input), window.location.origin);
        return url.pathname === '/api/alerts/summary' && url.searchParams.get('site_id') === 'site-a';
      })).toBe(true);
      expect(fetchMock.mock.calls.some(([input]) => {
        const url = new URL(String(input), window.location.origin);
        return url.pathname === '/api/devices/summary' && url.searchParams.get('site_id') === 'site-a';
      })).toBe(true);
    });
    await screen.findByText('离线 2 台 · 告警 3 条');

    fireEvent.click(screen.getByRole('button', { name: /查看活动告警/ }));
    expect(navigate).toHaveBeenCalledWith('/alerts/desk?status=unresolved&site_id=site-a');
    fireEvent.click(screen.getByRole('button', { name: '查看离线设备' }));
    expect(navigate).toHaveBeenCalledWith('/assets/network-devices?status=offline&site_id=site-a&site_name=WH-DC-01');
  });

  it('routes every todo action to its filtered business page', async () => {
    const navigate = renderHome();
    await screen.findByText('漂移 4 台 · 备份失败 5 台');

    [
      '查看离线设备',
      '查看活动告警',
      '查看配置漂移',
      '查看备份失败',
      '查看失败作业',
      '个人待办',
      '团队待办',
    ].forEach((label) => fireEvent.click(screen.getByRole('button', { name: label })));

    expect(navigate.mock.calls.map(([path]) => path)).toEqual([
      '/assets/network-devices?status=offline&site_id=all',
      '/alerts/desk?status=unresolved',
      '/config/drift?site_id=all',
      '/config/backup?run_id=batch-1&status=failed',
      '/automation/history?source=playbook&status=failed&window_hours=24',
      '/change-orders/my-todo',
      '/change-orders/group-todo',
    ]);
  });

  it('preserves all module routes and the six existing shortcut routes', async () => {
    const navigate = renderHome();
    await screen.findByText('在线 7 · 离线 2 · 未知 1');

    const shortcutArea = within(screen.getByRole('region', { name: '待处理与快捷入口' }));
    const moduleArea = within(screen.getByRole('region', { name: '全部功能' }));
    const clicks: Array<{ area: 'shortcuts' | 'modules'; label: string; path: string }> = [
      { area: 'shortcuts', label: '快速登录', path: '/access/workspace' },
      { area: 'shortcuts', label: '添加设备', path: '/assets/dashboard' },
      { area: 'shortcuts', label: '实时监控', path: '/monitor/overview' },
      { area: 'shortcuts', label: '查看告警', path: '/alerts/desk' },
      { area: 'shortcuts', label: '配置差异', path: '/config/diff' },
      { area: 'shortcuts', label: '智能排障', path: '/ai/center' },
      { area: 'modules', label: '操作工作台', path: '/access/workspace' },
      { area: 'modules', label: '实时监控', path: '/monitor/overview' },
      { area: 'modules', label: '告警管理', path: '/alerts/desk' },
      { area: 'modules', label: '自动化', path: '/automation/quick-ops' },
      { area: 'modules', label: '资产与配置', path: '/assets/dashboard' },
      { area: 'modules', label: 'CMDB 基础数据', path: '/cmdb/credentials' },
      { area: 'modules', label: 'IPAM 地址管理', path: '/ipam/ips' },
      { area: 'modules', label: '资源总览', path: '/dcim/overview' },
      { area: 'modules', label: '机房管理', path: '/dcim/rooms' },
      { area: 'modules', label: '机柜管理', path: '/dcim/racks' },
      { area: 'modules', label: '光配管理', path: '/dcim/odf' },
      { area: 'modules', label: '配置管理', path: '/config/backup' },
      { area: 'modules', label: '工单管理', path: '/change-orders/all' },
      { area: 'modules', label: '容量与报表', path: '/capacity/analysis' },
      { area: 'modules', label: 'AI 中心', path: '/ai/center' },
      { area: 'modules', label: '平台管理', path: '/management/audit' },
    ];
    clicks.forEach(({ area, label }) => {
      const section = area === 'shortcuts' ? shortcutArea : moduleArea;
      fireEvent.click(section.getByRole('button', { name: label }));
    });

    expect(navigate.mock.calls.map(([path]) => path)).toEqual(clicks.map(({ path }) => path));
  });

  it('shows stale platform health as unknown and does not request it for a non-admin', async () => {
    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      const url = new URL(String(input), window.location.origin);
      const payloadByPath: Record<string, unknown> = {
        '/api/devices/summary': deviceSummary,
        '/api/alerts/summary': alertSummary,
        '/api/change-orders/summary': workOrderSummary,
        '/api/config-drift/summary': driftSummary,
        '/api/configs/backup-failures-summary': backupSummary,
        '/api/playbooks/summary': automationSummary,
        '/api/health/resources': { ...platformSnapshot, updated_at: '2020-01-01T00:00:00Z' },
      };
      return Promise.resolve(response(payloadByPath[url.pathname] || {}, Boolean(payloadByPath[url.pathname]), payloadByPath[url.pathname] ? 200 : 404));
    });

    renderHome({ hostResources: { ...platformSnapshot, updated_at: '2020-01-01T00:00:00Z' } as any });
    await screen.findByText('健康采样已过期');
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);

    cleanup();
    fetchMock.mockClear();
    renderHome({ userRole: 'Viewer', currentUser: { id: 'viewer-1', username: 'viewer', role: 'Viewer' } as any });
    await screen.findByText('在线 7 · 离线 2 · 未知 1');
    expect(screen.queryByText('平台状态')).toBeNull();
    expect(fetchMock.mock.calls.some(([input]) => String(input).startsWith('/api/health/resources'))).toBe(false);
  });

  it('keeps an unrecognized platform health status unknown', async () => {
    renderHome({
      hostResources: { ...platformSnapshot, status: 'unknown' } as any,
    });

    await screen.findByText('在线 7 · 离线 2 · 未知 1');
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

    await screen.findByText('在线 7 · 离线 2 · 未知 1');
    expect(screen.getByText('正常')).toBeTruthy();
    expect(screen.queryByText(/CPU|0%/)).toBeNull();
  });
});
