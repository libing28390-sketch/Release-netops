import React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import { WanCircuitForm } from '../components/wan-circuits/WanCircuitForm';
import type { WanCircuitOptions } from '../types/wan-circuits';
import WanCircuitsPage from './WanCircuitsPage';

vi.mock('../contexts/AppDomainContext', () => ({
  useCoreApp: () => ({ language: 'zh', showToast: vi.fn(), currentUser: { role: 'Operator' } }),
}));

const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: vi.fn().mockResolvedValue(body),
}) as unknown as Response;

describe('WanCircuitsPage deep links', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/wan-options')) return Promise.resolve(response({ devices: [], interfaces: [], sites: [] }));
      if (url.includes('/outbound-targets')) return Promise.resolve(response({ items: [{ id: 'target-1', target_name: 'Public DNS', host: '1.1.1.1', probe_type: 'ICMP_PING', is_active: true }], total: 1 }));
      if (url.includes('/wan-probe-capabilities?')) return Promise.resolve(response({
        executors: [{
          id: 'executor-1', type: 'platform', label: 'Platform executor', online: true,
          supports_path_verification: true,
          route_modes: [{ mode: 'default', supported: true }, { mode: 'source_ip', supported: true }],
          probe_scopes: [{ scope: 'access_segment', supported: true }, { scope: 'end_to_end_service', supported: false, reason: 'No service path adapter' }],
        }],
        endpoints: [{
          id: 'endpoint-a', side: 'A', endpoint_type: 'managed', binding_valid: true,
          tenant_id: 'tenant-default', site_id: 'site-1', device_id: 'device-1',
          interface_id: 'interface-1', if_index: 1, endpoint_name: 'Gi0/0',
        }],
      }));
      if (url.includes('/wan-probe-bindings?')) return Promise.resolve(response({ items: [{ id: 'binding-1', link_id: 'deep-circuit', target_id: 'target-1', target_name: 'Public DNS', host: '1.1.1.1', probe_type: 'ICMP_PING', purpose: 'availability', route_mode: 'source_ip', source_ip: '192.0.2.10', priority: 10, enabled: true, route_evidence: { evidence_status: 'insufficient_capability' } }] }));
      if (url.includes('/wan-links/deep-circuit/sla-policy')) return Promise.resolve(response({ success: true, item: { policy_version: 1, policy: { availability_target_pct: 99.9 } } }));
      if (url.includes('/wan-links/deep-circuit/history')) return Promise.resolve(response({ history: [], events: [], start_time: null, end_time: null }));
      if (url.includes('/wan-links/deep-circuit/sla')) return Promise.resolve(response({ status: 'insufficient_data', reason_code: 'path_evidence_unavailable', availability_pct: null, availability: { value: null, lower_bound: null, upper_bound: null }, coverage_pct: null, slots: 0 }));
      if (url.includes('/wan-links/deep-circuit')) return Promise.resolve(response({ item: { id: 'deep-circuit', link_name: 'Deep circuit', site_id: 'site-1', site_name: '深链站点', device_id: 'device-1', interface_id: 'interface-1', interface_name: 'Gi0/0', if_index: 1, contracted_download_bps: 1000000, contracted_upload_bps: 1000000, endpoints: [{ side: 'A', endpoint_type: 'managed', site_id: 'site-1', device_id: 'device-1', interface_id: 'interface-1', endpoint_name: 'Gi0/0', counter_orientation: 'normal', measurement_scope: 'shared_interface' }, { side: 'Z', endpoint_type: 'unmanaged', site_id: 'site-1', endpoint_name: 'Provider handoff', counter_orientation: 'normal', measurement_scope: 'dedicated' }] } }));
      if (url.includes('/wan-links?')) return Promise.resolve(response({ items: [], total: 0, page: 1, page_size: 20, summary: { total: 0, healthy: 0, risky: 0, active_alerts: 0 } }));
      return Promise.resolve(response({}));
    }));
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('keeps a deep-linked selection when the current list page is empty', async () => {
    render(<MemoryRouter initialEntries={['/monitor/circuits/deep-circuit']}><WanCircuitsPage /></MemoryRouter>);

    expect(await screen.findByText('Deep circuit')).toBeTruthy();
    await waitFor(() => expect(screen.getByText(/Provider handoff/)).toBeTruthy());
    expect(await screen.findByText(/共享物理接口/)).toBeTruthy();
    expect(await screen.findByText(/能力不足/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '编辑绑定' }));
    expect((screen.getByRole('option', { name: /应用/ }) as HTMLOptionElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText('探针用途'), { target: { value: 'quality' } });
    fireEvent.click(screen.getByRole('button', { name: '保存修改' }));
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input, init]) => String(input).includes('/wan-probe-bindings/binding-1') && init?.method === 'PATCH' && JSON.parse(String(init.body)).purpose === 'quality')).toBe(true));
    fireEvent.click(screen.getByRole('button', { name: '编辑策略' }));
    fireEvent.click(screen.getByRole('button', { name: '保存策略' }));
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input, init]) => String(input).includes('/sla-policy') && init?.method === 'PUT' && JSON.parse(String(init.body)).expected_version === 0)).toBe(true));
    expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes('/wan-links/deep-circuit'))).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: '关闭详情' }));
    expect(screen.queryByRole('dialog', { name: '线路详情' })).toBeNull();
  });

  it('opens an interface evidence link using the circuit and endpoint identifiers', async () => {
    const fetchMock = vi.mocked(fetch);
    const originalFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation((input, init) => String(input).includes('/evidence?')
      ? Promise.resolve(response({ record: { description: 'WAN handoff evidence' }, samples: [] }))
      : originalFetch(input, init));
    render(<MemoryRouter initialEntries={['/monitor/circuits/deep-circuit']}><WanCircuitsPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('link', { name: 'Gi0/0' }));
    expect(await screen.findByText('WAN handoff evidence')).toBeTruthy();
    expect(fetchMock.mock.calls.some(([input]) => String(input).endsWith('/wan-links/deep-circuit/evidence?kind=interface&side=A'))).toBe(true);
    expect(screen.getByRole('dialog', { name: '线路详情' })).toBeTruthy();
  });

  it('saves existing circuit metadata without rediscovering its unchanged endpoints', async () => {
    render(<MemoryRouter initialEntries={['/monitor/circuits/deep-circuit']}><WanCircuitsPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: '编辑线路' }));
    const form = within(screen.getByRole('dialog', { name: 'Deep circuit' }));
    fireEvent.change(form.getByLabelText(/线路名称/), { target: { value: 'Renamed circuit' } });
    fireEvent.click(form.getByRole('button', { name: '保存线路' }));
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([url, init]) => String(url).endsWith('/wan-links/deep-circuit')
      && init?.method === 'PATCH' && JSON.parse(String(init.body)).link_name === 'Renamed circuit')).toBe(true));
  });

  it('requires confirmation before deleting and returns from the removed circuit', async () => {
    render(<MemoryRouter initialEntries={['/monitor/circuits/deep-circuit']}><WanCircuitsPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: '删除线路' }));
    const dialog = within(screen.getByRole('dialog', { name: '删除线路' }));
    expect(dialog.getByText(/历史|已采集的样本/)).toBeTruthy();
    const deletes = () => vi.mocked(fetch).mock.calls.filter(([, init]) => init?.method === 'DELETE');
    expect(deletes()).toHaveLength(0);
    fireEvent.click(dialog.getByRole('button', { name: '确认删除' }));
    await waitFor(() => expect(screen.queryByRole('dialog', { name: '线路详情' })).toBeNull());
    expect(deletes().map(([url]) => url)).toEqual(['/api/monitoring/wan-links/deep-circuit']);
  });

  it('keeps the current circuit visible while a manual refresh is in flight', async () => {
    render(<MemoryRouter initialEntries={['/monitor/circuits/deep-circuit']}><WanCircuitsPage /></MemoryRouter>);
    await screen.findByText('Deep circuit');
    const refresh = screen.getByRole<HTMLButtonElement>('button', { name: '刷新详情' });
    const fetchMock = vi.mocked(fetch);
    const detailPath = '/api/monitoring/wan-links/deep-circuit';
    const listRequests = () => fetchMock.mock.calls.filter(([input]) => String(input).includes('/wan-links?')).length;
    const refreshList = screen.getByRole<HTMLButtonElement>('button', { name: /^刷新$/ });
    await waitFor(() => expect(refreshList.disabled).toBe(false));
    const initialListRequests = listRequests();
    fireEvent.click(refreshList);
    await waitFor(() => expect(listRequests()).toBe(initialListRequests + 1));
    expect(fetchMock.mock.calls.filter(([input]) => String(input) === detailPath)).toHaveLength(1);
    const originalFetch = fetchMock.getMockImplementation()!;
    let release: (() => void) | undefined;
    fetchMock.mockImplementation((input, init) => String(input) === detailPath
      ? new Promise((resolve, reject) => {
        release = () => { Promise.resolve(originalFetch(input, init)).then(resolve, reject); };
      })
      : originalFetch(input, init));

    fireEvent.click(refresh);
    expect(refresh.disabled).toBe(true);
    expect(screen.getByText('Deep circuit')).toBeTruthy();
    expect(screen.getByRole('dialog', { name: '线路详情' })).toBeTruthy();
    release?.();
    await waitFor(() => expect(refresh.disabled).toBe(false));
    expect(fetchMock.mock.calls.filter(([input]) => String(input) === detailPath)).toHaveLength(2);
  });

  it('shows independent A and Z history and opens Grafana with the endpoint filters', async () => {
    const fetchMock = vi.mocked(fetch);
    const originalFetch = fetchMock.getMockImplementation()!;
    const grafanaUrl = '/grafana/d/nexora-wan-circuits/nexora-wan-circuits?var-a_ifindex=7&var-z_ifindex=8';
    const sampledAt = '2026-12-07T05:00:00Z';
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes('/wan-links/deep-circuit/history')) {
        return response({
          history: [],
          endpoint_history: {
            A: [{ sampled_at: sampledAt, download_bps: 12_000_000, upload_bps: 0 }],
            Z: [{ sampled_at: sampledAt, download_bps: 34_000_000, upload_bps: 0 }],
          },
        });
      }
      const result = await originalFetch(input, init);
      if (url !== '/api/monitoring/wan-links/deep-circuit') return result;
      const { item } = await result.json();
      return response({ item: {
        ...item, grafana_url: grafanaUrl,
        endpoints: item.endpoints.map((endpoint: { side: string }) => endpoint.side === 'Z'
          ? { ...endpoint, endpoint_type: 'managed', counter_orientation: 'reversed' } : endpoint),
      } });
    });
    render(<MemoryRouter initialEntries={['/monitor/circuits/deep-circuit']}><WanCircuitsPage /></MemoryRouter>);

    expect((await screen.findByRole('link', { name: 'Grafana' })).getAttribute('href')).toContain(grafanaUrl);
    expect(await screen.findByText('Z → A · A 端入')).toBeTruthy();
    expect(await screen.findByText('Z → A · Z 端出')).toBeTruthy();
    expect(screen.getAllByText('12.0 Mbps').length).toBeGreaterThan(0);
    expect(screen.getAllByText('34.0 Mbps').length).toBeGreaterThan(0);
  });

  it('keeps the selected history range and missing Z evidence during read-only polling', async () => {
    const timers = vi.spyOn(window, 'setInterval');
    try {
      render(<MemoryRouter initialEntries={['/monitor/circuits/deep-circuit']}><WanCircuitsPage /></MemoryRouter>);
      expect(await screen.findByText('接口与流量未采集')).toBeTruthy();
      expect(screen.getByText('逻辑线路 · 路径未验证')).toBeTruthy();
      const range = screen.getByRole('button', { name: '15 分钟' });
      fireEvent.click(range);
      const historyRequests = () => vi.mocked(fetch).mock.calls.filter(
        ([url]) => String(url).endsWith('/history?history_minutes=15'),
      ).length;
      await waitFor(() => expect(historyRequests()).toBe(1));
      const interval = timers.mock.calls.filter(([, delay]) => delay === 60_000).at(-1)?.[0];
      expect(typeof interval).toBe('function');
      await waitFor(() => expect(screen.getByRole<HTMLButtonElement>('button', { name: '刷新详情' }).disabled).toBe(false));
      await act(async () => (interval as () => void)());
      expect(historyRequests()).toBe(2);
      expect(range.getAttribute('aria-pressed')).toBe('true');
      expect(screen.getByRole('dialog', { name: '线路详情' })).toBeTruthy();
      expect(vi.mocked(fetch).mock.calls.every(([, init]) => (init?.method ?? 'GET') === 'GET')).toBe(true);
    } finally {
      timers.mockRestore();
    }
  });

  it('requests circuit evidence filters before pagination', async () => {
    const timers = vi.spyOn(window, 'setInterval');
    try {
      render(<MemoryRouter initialEntries={['/monitor/circuits']}><WanCircuitsPage /></MemoryRouter>);
      fireEvent.change(screen.getByLabelText('运营商筛选'), { target: { value: 'Test ISP' } });
      fireEvent.change(screen.getByLabelText('线路状态'), { target: { value: 'unknown' } });
      fireEvent.change(screen.getByLabelText('监控模式'), { target: { value: 'dual_endpoint' } });
      fireEvent.change(screen.getByLabelText('SNMP 采样覆盖'), { target: { value: 'partial' } });
      const listRequests = () => vi.mocked(fetch).mock.calls.filter(([input]) => String(input).includes('/wan-links?'));
      await waitFor(() => {
        const query = new URL(String(listRequests().at(-1)?.[0]), window.location.origin).searchParams;
        expect(Object.fromEntries(query)).toMatchObject({
          page: '1', provider: 'Test ISP', health_status: 'unknown', monitoring_mode: 'dual_endpoint', endpoint_coverage: 'partial',
        });
      });
      await screen.findByText('暂无专线');
      const priorRequest = listRequests().at(-1)?.[0];
      const count = listRequests().length;
      const poll = timers.mock.calls.filter(([, delay]) => delay === 60_000).at(-1)?.[0] as () => void;
      await act(async () => poll());
      expect(listRequests()).toHaveLength(count + 1);
      expect(listRequests().at(-1)?.[0]).toBe(priorRequest);
    } finally {
      timers.mockRestore();
    }
  });

  it('queries only the selected probe series and keeps its measurement separate from SNMP', async () => {
    const fetchMock = vi.mocked(fetch);
    const originalFetch = fetchMock.getMockImplementation()!;
    fetchMock.mockImplementation(async (input, init) => {
      const url = String(input);
      if (url.includes('/probe-history?')) {
        return response({ points: [{ bucket_at: '2026-12-08T08:00:00Z', latency_ms: 6, packet_loss_percent: 0, status: 'success' }] });
      }
      const original = await originalFetch(input, init);
      if (!url.endsWith('/wan-links/deep-circuit')) return original;
      const body = await original.json();
      body.item.nqa_results = [{ binding_id: 'nqa-binding', binding_current: true, adapter: 'h3c_icmp', instance_id: 'admin/test', target_ip: '192.0.2.20' }];
      body.item.probe_samples = [{ protocol: 'ICMP_PING', context_id: 'icmp-binding', target_host: '192.0.2.20', executor_id: 'worker-a' }];
      return response(body);
    });
    render(<MemoryRouter initialEntries={['/monitor/circuits/deep-circuit']}><WanCircuitsPage /></MemoryRouter>);
    const series = await screen.findByLabelText('探测序列');
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/probe-history?'))).toBe(false);
    fireEvent.change(series, { target: { value: 'nqa:nqa-binding' } });
    expect(await screen.findByRole('option', { name: '丢包率' })).toBeTruthy();
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('/probe-history?source=nqa&series_id=nqa-binding&history_minutes=1440'))).toBe(true);
    expect(fetchMock.mock.calls.some(([input]) => String(input).includes('series_id=icmp-binding'))).toBe(false);
  });
});

describe('WanCircuitForm measurement scope', () => {
  afterEach(() => cleanup());

  it('submits the selected shared interface scope on the A endpoint', async () => {
    const options: WanCircuitOptions = {
      sites: [{ id: 'site-a', site_name: 'Site A', timezone: 'Asia/Tokyo' }],
      devices: [{ id: 'device-a', site_id: 'site-a', hostname: 'router-a' }],
      interfaces: [
        { id: 'interface-a', device_id: 'device-a', interface_name: 'Gi0/0', if_index: 1 },
        { id: 'interface-unverified', device_id: 'device-a', interface_name: 'Et0/1', if_index: null },
      ],
    };
    const onSubmit = vi.fn();
    render(<WanCircuitForm item={null} options={options} language="zh" onRefreshDeviceInterfaces={vi.fn().mockResolvedValue(undefined)} onSubmit={onSubmit} onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText(/线路名称/), { target: { value: 'Shared circuit' } });
    fireEvent.change(screen.getByLabelText('接入服务类型 *'), { target: { value: 'dia' } });
    fireEvent.change(screen.getByLabelText('本端站点 *'), { target: { value: 'site-a' } });
    expect(screen.getByText(/当前线路时区：Asia\/Tokyo/)).toBeTruthy();
    fireEvent.click(screen.getByLabelText('本端设备 *'));
    fireEvent.click(await screen.findByRole('option', { name: 'router-a' }));
    await waitFor(() => expect((screen.getByLabelText('本端连接专线的端口 *') as HTMLInputElement).disabled).toBe(false));
    fireEvent.click(screen.getByLabelText('本端连接专线的端口 *'));
    fireEvent.click(await screen.findByRole('option', { name: 'Gi0/0' }));
    expect(screen.queryByRole('option', { name: /Et0\/1/ })).toBeNull();
    expect(screen.getByText(/Site A · router-a · Gi0\/0/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('双向对称带宽（Mbps）'), { target: { value: '100' } });
    expect(screen.getByText('监控设置（可选）').closest('details')?.open).toBe(false);
    fireEvent.click(screen.getByText('监控设置（可选）'));
    fireEvent.click(screen.getByLabelText('为这条线路单独设置时区'));
    fireEvent.change(screen.getByLabelText('线路时区'), { target: { value: 'Asia/Shanghai' } });
    fireEvent.change(screen.getByLabelText('本端（A 端）接口是否只承载本专线？'), { target: { value: 'shared_interface' } });
    expect(screen.getByText(/设备只能提供整个端口的合计流量/)).toBeTruthy();
    expect(screen.queryByLabelText('对端（Z 端）端口计数方向')).toBeNull();
    fireEvent.change(screen.getByLabelText('对端名称 *'), { target: { value: 'Provider handoff' } });
    fireEvent.click(screen.getByRole('button', { name: '保存线路' }));
    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
      link_role: 'standalone',
      timezone: 'Asia/Shanghai',
      contracted_download_mbps: 100,
      contracted_upload_mbps: 100,
      endpoints: expect.arrayContaining([expect.objectContaining({ side: 'A', measurement_scope: 'shared_interface' })]),
    }));
  });

  it('maps asymmetric bandwidth to remote-to-local download and local-to-remote upload', async () => {
    const options: WanCircuitOptions = {
      sites: [{ id: 'site-a', site_name: 'Site A', timezone: 'Asia/Shanghai' }],
      devices: [{ id: 'device-a', site_id: 'site-a', hostname: 'router-a' }],
      interfaces: [{ id: 'interface-a', device_id: 'device-a', interface_name: 'Gi0/0', if_index: 7 }],
    };
    const onSubmit = vi.fn();
    render(<WanCircuitForm item={null} options={options} language="zh" onRefreshDeviceInterfaces={vi.fn().mockResolvedValue(undefined)} onSubmit={onSubmit} onClose={vi.fn()} />);

    fireEvent.change(screen.getByLabelText(/线路名称/), { target: { value: 'Asymmetric circuit' } });
    fireEvent.change(screen.getByLabelText('接入服务类型 *'), { target: { value: 'mpls_l3vpn' } });
    fireEvent.change(screen.getByLabelText('冗余角色'), { target: { value: 'backup' } });
    fireEvent.change(screen.getByLabelText('本端站点 *'), { target: { value: 'site-a' } });
    fireEvent.click(screen.getByLabelText('本端设备 *'));
    fireEvent.click(await screen.findByRole('option', { name: 'router-a' }));
    fireEvent.click(screen.getByLabelText('本端连接专线的端口 *'));
    fireEvent.click(await screen.findByRole('option', { name: 'Gi0/0' }));
    fireEvent.change(screen.getByLabelText('对端名称 *'), { target: { value: 'Carrier handoff' } });
    fireEvent.click(screen.getByLabelText('上下行合同带宽不同（非对称）'));
    fireEvent.change(screen.getByLabelText('对端 → 本端（Z→A，下行 Mbps）'), { target: { value: '200' } });
    fireEvent.change(screen.getByLabelText('本端 → 对端（A→Z，上行 Mbps）'), { target: { value: '100' } });
    fireEvent.click(screen.getByRole('button', { name: '保存线路' }));

    expect(onSubmit).toHaveBeenCalledWith(expect.objectContaining({
      service_type: 'mpls_l3vpn',
      link_role: 'backup',
      contracted_download_mbps: 200,
      contracted_upload_mbps: 100,
    }));
  });

  it('explains when the selected device has no verified SNMP interfaces', async () => {
    const options: WanCircuitOptions = {
      sites: [{ id: 'site-a', site_name: 'Site A' }],
      devices: [{ id: 'device-a', site_id: 'site-a', hostname: 'router-a' }],
      interfaces: [{ id: 'interface-unverified', device_id: 'device-a', interface_name: 'Et0/1', if_index: null }],
    };
    const onRefreshDeviceInterfaces = vi.fn().mockResolvedValue(undefined);
    render(<WanCircuitForm item={null} options={options} language="zh" onRefreshDeviceInterfaces={onRefreshDeviceInterfaces} onSubmit={vi.fn()} onClose={vi.fn()} />);
    fireEvent.change(screen.getByLabelText('本端站点 *'), { target: { value: 'site-a' } });
    fireEvent.click(screen.getByLabelText('本端设备 *'));
    fireEvent.click(await screen.findByRole('option', { name: 'router-a' }));

    expect(onRefreshDeviceInterfaces).not.toHaveBeenCalled();
    expect((await screen.findByText(/没有可验证的接口/)).textContent).toContain('可手动刷新端口');
    fireEvent.click(screen.getByRole('button', { name: '刷新本端端口' }));
    await waitFor(() => expect(onRefreshDeviceInterfaces).toHaveBeenCalledWith('device-a', 'create'));
    expect(screen.queryByRole('option', { name: /Et0\/1/ })).toBeNull();
  });

  it('explains endpoint type and shows collection settings only for a managed remote device', async () => {
    const options: WanCircuitOptions = {
      sites: [{ id: 'site-a', site_name: 'Site A' }],
      devices: [{ id: 'device-a', site_id: 'site-a', hostname: 'router-a' }],
      interfaces: [{ id: 'interface-a', device_id: 'device-a', interface_name: 'Gi0/0', if_index: 1 }],
    };
    const onRefreshDeviceInterfaces = vi.fn().mockResolvedValue(undefined);
    render(<WanCircuitForm item={null} options={options} language="zh" onRefreshDeviceInterfaces={onRefreshDeviceInterfaces} onSubmit={vi.fn()} onClose={vi.fn()} />);

    expect(screen.getByText(/A、Z 只是线路两端的代号，不代表上行或下行/)).toBeTruthy();
    expect(screen.getByText(/与本端结构一致；差别只在于对端是否由本系统纳管/)).toBeTruthy();
    expect(screen.queryByLabelText('对端（Z 端）端口计数方向')).toBeNull();
    expect(screen.queryByLabelText('对端（Z 端）接口是否只承载本专线？')).toBeNull();

    fireEvent.change(screen.getByLabelText('对端类型'), { target: { value: 'managed' } });
    expect(screen.getByText('监控设置（可选）').closest('details')?.open).toBe(false);
    fireEvent.click(screen.getByText('监控设置（可选）'));
    expect(screen.getByLabelText('对端（Z 端）端口计数方向')).toBeTruthy();
    expect(screen.getByLabelText('对端（Z 端）接口是否只承载本专线？')).toBeTruthy();
    fireEvent.change(screen.getByLabelText('对端站点 *'), { target: { value: 'site-a' } });
    fireEvent.click(screen.getByLabelText('对端设备 *'));
    fireEvent.click(await screen.findByRole('option', { name: 'router-a' }));
    expect(onRefreshDeviceInterfaces).not.toHaveBeenCalled();
    fireEvent.click(screen.getByLabelText('对端连接专线的端口 *'));
    expect(await screen.findByRole('option', { name: 'Gi0/0' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '刷新对端端口' }));
    await waitFor(() => expect(onRefreshDeviceInterfaces).toHaveBeenCalledWith('device-a', 'create'));
  });
});

describe('WanCircuitsPage explicit interface refresh', () => {
  beforeEach(() => {
    let refreshed = false;
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes('/interfaces/refresh') && init?.method === 'POST') {
        refreshed = true;
        return Promise.resolve(response({
          success: true,
          interfaces: [{ id: 'interface-live', device_id: 'device-a', interface_name: 'Gi0/0', if_index: 17 }],
          total: 1,
        }));
      }
      if (url.includes('/wan-options')) {
        const mode = new URLSearchParams(url.split('?')[1] || '').get('mode');
        return Promise.resolve(response({
          sites: mode === 'sites' ? [{ id: 'site-a', site_name: '总部', timezone: 'Asia/Shanghai' }] : [],
          devices: mode === 'devices' ? [{ id: 'device-a', site_id: 'site-a', hostname: 'edge-router' }] : [],
          device: mode === 'interfaces' ? { id: 'device-a', site_id: 'site-a', hostname: 'edge-router' } : undefined,
          interfaces: mode === 'interfaces' && refreshed
            ? [{ id: 'interface-live', device_id: 'device-a', interface_name: 'Gi0/0', if_index: 17 }]
            : [],
          total: 1,
          has_more: false,
        }));
      }
      if (url.includes('/wan-links?')) return Promise.resolve(response({ items: [], total: 0, page: 1, page_size: 20, summary: {} }));
      return Promise.resolve(response({}));
    }));
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('refreshes selected device ports only after an explicit action', async () => {
    render(<MemoryRouter initialEntries={['/monitor/circuits']}><WanCircuitsPage /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: '注册线路' }));
    fireEvent.change(screen.getByLabelText('本端站点 *'), { target: { value: 'site-a' } });
    const devicePicker = screen.getByLabelText('本端设备 *');
    fireEvent.click(devicePicker);
    fireEvent.change(devicePicker, { target: { value: 'edge' } });
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input]) => String(input).includes('keyword=edge'))).toBe(true));
    await screen.findByRole('option', { name: 'edge-router' });
    fireEvent.keyDown(devicePicker, { key: 'ArrowDown' });
    fireEvent.keyDown(devicePicker, { key: 'Enter' });

    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([input, init]) => String(input).includes('/interfaces/refresh') && init?.method === 'POST')).toBe(false));
    fireEvent.click(await screen.findByRole('button', { name: '刷新本端端口' }));
    const portPicker = screen.getByLabelText('本端连接专线的端口 *') as HTMLInputElement;
    await waitFor(() => expect(portPicker.disabled).toBe(false));
    fireEvent.click(portPicker);
    expect(await screen.findByRole('option', { name: 'Gi0/0' })).toBeTruthy();
    expect(vi.mocked(fetch).mock.calls.some(([input, init]) => String(input).includes('/interfaces/refresh?action=create') && init?.method === 'POST')).toBe(true);
  });
});
