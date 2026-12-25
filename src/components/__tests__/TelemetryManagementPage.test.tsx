import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { TelemetryCollectorOption, TelemetrySimulationResult, TelemetrySubscription } from '../../types/telemetry';
import TelemetryManagementPage from '../TelemetryManagementPage';

const mockTelemetryApi = vi.hoisted(() => ({
  getTelemetryCollectors: vi.fn(), getTelemetryTemplates: vi.fn(), getTelemetryTlsProfiles: vi.fn(),
  getTelemetryDeviceConfig: vi.fn(), getTelemetryProfiles: vi.fn(), getTelemetrySubscriptions: vi.fn(),
  getTelemetryCollectorCapacity: vi.fn(), getTelemetrySubscriptionStatus: vi.fn(), saveTelemetryDeviceConfig: vi.fn(),
  createTelemetrySubscription: vi.fn(), runTelemetrySubscriptionAction: vi.fn(), simulateTelemetrySubscription: vi.fn(),
  deleteTelemetrySubscription: vi.fn(), createTelemetryTemplate: vi.fn(), updateTelemetryTemplateDraft: vi.fn(),
  publishTelemetryTemplate: vi.fn(), createTelemetryTlsProfile: vi.fn(),
}));
vi.mock('../../api/telemetry', () => mockTelemetryApi);

const SAMPLE_SUBSCRIPTION: TelemetrySubscription = {
  id: 'sub-1', name: '核心交换机遥测订阅', device_id: 'dev-1', device_name: 'CORE-C9300', asset_tag: 'AST-9300',
  collector_id: 'telemetry-collector-local', collector_name: 'Local Telemetry Collector', profile_id: 'prof-cisco-iosxe',
  profile_name: 'cisco_iosxe_mdt_grpc', template_id: 'tpl-cisco-iosxe', template_name: 'cisco_iosxe_mdt_grpc_official_standard',
  template_version: 1, interval_seconds: 10, desired_enabled: true,
  runtime: { publish_state: 'APPLIED', connection_state: 'AWAITING_DEVICE', data_state: 'NO_DATA' },
};
const SAMPLE_SIMULATION: TelemetrySimulationResult = {
  subscription_id: 'sub-1', device_id: 'dev-1', hostname: 'CORE-C9300', vendor: 'cisco',
  protocol_profile: 'cisco_iosxe_mdt_grpc', wire_format: 'Cisco MDT kvGPB',
  simulated_paths: ['/process-cpu-ios-xe-oper:cpu-usage/cpu-utilization'],
  decoded_frames: [{ sensor_path: '/process-cpu-ios-xe-oper:cpu-usage/cpu-utilization', wire_bytes: 142, sample_count: 1 }],
  active_series: 1, sample_rate: 0.1,
  normalized_samples: ['nexora_telemetry_cisco_cpu_usage_percent{hostname="CORE-C9300",simulated="true",vendor="cisco"} 24.5'],
  runtime: { publish_state: 'APPLIED', connection_state: 'CONNECTED', data_state: 'FRESH' }, simulated_only: true,
};
const makeCollector = (overrides: Partial<TelemetryCollectorOption> = {}): TelemetryCollectorOption => ({
  id: 'telemetry-collector-local', name: 'Local Telemetry Collector', target_address: '10.10.0.50',
  grpc_port: 10051, endpoint_configured: true, collector_type: 'LOCAL', enabled: true, ...overrides,
});
const renderPage = (tab: 'capacity' | 'subscriptions', canManage = true) => render(
  <MemoryRouter initialEntries={[`/monitor/telemetry-management/${tab}`]}>
    <TelemetryManagementPage canManage={canManage} {...(canManage ? { devices: [] } : {})} />
  </MemoryRouter>,
);

describe('TelemetryManagementPage Phase 2C hardening', () => {
  afterEach(() => { cleanup(); });
  beforeEach(() => {
    mockTelemetryApi.getTelemetryProfiles.mockResolvedValue({ items: [], total: 0, page: 1, page_size: 100 });
    mockTelemetryApi.getTelemetryCollectors.mockResolvedValue({ items: [makeCollector({ runtime_health: { listener_online: true, checked_at: '2026-12-02T15:00:00Z', accepted_messages: 128, rejected_messages: 0, forwarded_samples: 1024, uptime_seconds: 3600 } })] });
    mockTelemetryApi.getTelemetryCollectorCapacity.mockResolvedValue(null);
    mockTelemetryApi.getTelemetrySubscriptions.mockResolvedValue({ items: [SAMPLE_SUBSCRIPTION], total: 42, page: 1, page_size: 20, summary: { total: 42, enabled: 35, connected: 28, awaiting: 5, disabled: 7, failed: 2 } });
    mockTelemetryApi.simulateTelemetrySubscription.mockResolvedValue(SAMPLE_SIMULATION);
  });

  it('shows live listener_online status and live counters when receiver is reachable', async () => {
    renderPage('capacity');
    await waitFor(() => expect(screen.getByText('监听就绪')).toBeTruthy());
    expect(document.body.textContent).toContain('已接收 128 帧');
    expect(document.body.textContent).toContain('已转发 1,024 样本');
    expect(screen.queryByText('未启动 / 不可达')).toBeNull();
  });

  it('shows rose offline pill when runtime_health.listener_online is false instead of hardcoded green', async () => {
    mockTelemetryApi.getTelemetryCollectors.mockResolvedValue({ items: [makeCollector({ runtime_health: { listener_online: false, checked_at: '2026-12-02T15:05:00Z', accepted_messages: null, forwarded_samples: null } })] });
    renderPage('capacity');
    await waitFor(() => expect(screen.getByText('未启动 / 不可达')).toBeTruthy());
    expect(screen.queryByText('监听就绪')).toBeNull();
  });

  it('renders full-dataset summary metrics & filter badges and queries backend with q/state on filter changes', async () => {
    renderPage('subscriptions');
    await waitFor(() => expect(screen.getByRole('button', { name: '全部 (42)' })).toBeTruthy());
    for (const text of ['42', '35', '2']) expect(screen.getByText(text)).toBeTruthy();
    for (const name of ['已连接推流 (28)', '等待设备推流 (5)', '已停用 (7)', '异常 / 告警 (2)']) expect(screen.getByRole('button', { name })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '异常 / 告警 (2)' }));
    await waitFor(() => expect(mockTelemetryApi.getTelemetrySubscriptions).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 20, state: 'failed' }), expect.any(AbortSignal)));
    fireEvent.change(screen.getByPlaceholderText('搜索订阅设备、订阅名称或协议档...'), { target: { value: 'CORE-C9300' } });
    await waitFor(() => expect(mockTelemetryApi.getTelemetrySubscriptions).toHaveBeenCalledWith(expect.objectContaining({ page: 1, page_size: 20, q: 'CORE-C9300', state: 'failed' }), expect.any(AbortSignal)));
  });

  it('requests only the final first page when searching and clearing from page two', async () => {
    const subscriptions = mockTelemetryApi.getTelemetrySubscriptions;
    renderPage('subscriptions');
    const search = screen.getByPlaceholderText('搜索订阅设备、订阅名称或协议档...');
    const openPageTwo = async () => {
      fireEvent.click(await screen.findByTitle('下一页'));
      await waitFor(() => expect((screen.getByLabelText('当前页') as HTMLInputElement).value).toBe('2'));
    };
    await openPageTwo();
    fireEvent.change(search, { target: { value: 'CORE-C9300' } });
    await waitFor(() => expect(subscriptions).toHaveBeenLastCalledWith({ page: 1, page_size: 20, q: 'CORE-C9300' }, expect.any(AbortSignal)));
    await openPageTwo();
    fireEvent.change(search, { target: { value: '' } });
    await waitFor(() => expect(subscriptions).toHaveBeenLastCalledWith({ page: 1, page_size: 20 }, expect.any(AbortSignal)));
    expect(subscriptions.mock.calls.map(([params]) => [params.page, params.q])).toEqual([[1, undefined], [2, undefined], [1, 'CORE-C9300'], [2, 'CORE-C9300'], [1, undefined]]);
    expect(mockTelemetryApi.getTelemetryProfiles).toHaveBeenCalledTimes(1);
    expect(mockTelemetryApi.getTelemetryCollectorCapacity).toHaveBeenCalledTimes(1);
  });

  it('resumes an interrupted initial request when input reverts before debounce', async () => {
    const subscriptions = mockTelemetryApi.getTelemetrySubscriptions;
    subscriptions.mockImplementationOnce(() => new Promise(() => {}));
    renderPage('subscriptions');
    const search = screen.getByPlaceholderText('搜索订阅设备、订阅名称或协议档...');
    const initialSignal = subscriptions.mock.calls[0][1] as AbortSignal;
    fireEvent.change(search, { target: { value: 'CORE' } });
    expect(initialSignal.aborted).toBe(true);
    fireEvent.change(search, { target: { value: '' } });
    expect(await screen.findByTitle('下一页')).toBeTruthy();
    expect(screen.queryByText('正在加载订阅…')).toBeNull();
    expect(subscriptions).toHaveBeenCalledTimes(2);
    expect(subscriptions).toHaveBeenLastCalledWith({ page: 1, page_size: 20 }, expect.any(AbortSignal));
  });

  it('falls back safely to current page counts when summary is omitted', async () => {
    mockTelemetryApi.getTelemetrySubscriptions.mockResolvedValue({ items: [SAMPLE_SUBSCRIPTION], total: 1, page: 1, page_size: 20 });
    renderPage('subscriptions');
    await waitFor(() => expect(screen.getByRole('button', { name: '全部 (1)' })).toBeTruthy());
    expect(screen.getByRole('button', { name: '等待设备推流 (1)' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '异常 / 告警 (0)' })).toBeTruthy();
  });

  it('uses the same overlapping status rules for legacy counts and filtered rows', async () => {
    mockTelemetryApi.getTelemetrySubscriptions.mockResolvedValue({
      items: [
        { ...SAMPLE_SUBSCRIPTION, id: 'a', name: '发布失败', runtime: { publish_state: 'FAILED' } },
        { ...SAMPLE_SUBSCRIPTION, id: 'b', name: '连接失败', runtime: { connection_state: 'ERROR' } },
        { ...SAMPLE_SUBSCRIPTION, id: 'c', name: '数据失败', runtime: { connection_state: 'CONNECTED', data_state: 'INVALID' } },
        { ...SAMPLE_SUBSCRIPTION, id: 'd', name: '尚未开通', desired_enabled: false, runtime: null },
      ],
      total: 4,
    });
    renderPage('subscriptions', false);
    fireEvent.click(await screen.findByRole('button', { name: '异常 / 告警 (3)' }));
    expect(screen.getAllByRole('button', { name: '模拟推流' })).toHaveLength(3);
    expect(screen.queryByText('尚未开通')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '已连接推流 (1)' }));
    expect(screen.getByText('数据失败')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '已停用 (1)' }));
    expect(screen.getByText('尚未开通')).toBeTruthy();
    expect((screen.getByRole('button', { name: '模拟推流' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('displays isolated simulation wording with simulated="true" non-pollution note', async () => {
    renderPage('subscriptions');
    await waitFor(() => expect(screen.getByRole('button', { name: /模拟推流/ })).toBeTruthy());
    fireEvent.click(screen.getByRole('button', { name: /模拟推流/ }));
    await waitFor(() => expect(screen.getByText('模拟演练结果 · 已打标 simulated="true"，不污染生产运行态')).toBeTruthy());
    expect(document.body.textContent).toContain('不污染生产运行态');
  });
});
