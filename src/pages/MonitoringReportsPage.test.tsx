import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import MonitoringReportsPage from './MonitoringReportsPage';
import { deferred, jsonResponse } from '../test/http';

const ReportRouteControls = () => {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate('/monitor/reports/devices')}>Open device report</button>;
};

const renderReport = (path: string, controls?: React.ReactNode) => render(
  <MemoryRouter initialEntries={[path]}>{controls}<MonitoringReportsPage language="en" /></MemoryRouter>,
);

const paginatedReportCases = [
  {
    label: 'interface report', path: '/monitor/reports/interfaces', rowName: (i: number) => `interface-device-${i}`,
    createItem: (i: number) => ({ id: `interface-${i}`, hostname: `interface-device-${i}`, vendor: 'Cisco', ip_address: `192.0.2.${i + 1}`, site_name: 'Lab', role: 'core', interface_name: `GigabitEthernet0/0/${i}`, oper_status: 'UP', speed_str: '1 Gbps', in_bps_str: '1 kb/s', out_bps_str: '1 kb/s', max_util: 10, total_errors: 0, alert_level: 'NORMAL', advice: 'Normal', sample_quality: 'GOOD' }),
  },
  {
    label: 'device report', path: '/monitor/reports/devices', rowName: (i: number) => `device-host-${i}`,
    createItem: (i: number) => ({ id: `device-${i}`, hostname: `device-host-${i}`, vendor: 'Cisco', platform: 'cisco_ios', ip_address: `192.0.2.${i + 1}`, site_name: 'Lab', role: 'core', status: 'ONLINE', cpu_usage: 10, memory_usage: 20, temperature_str: '40 °C', risk_level: 'NORMAL', advice: 'Normal', sample_quality: 'GOOD' }),
  },
  {
    label: 'outbound report', path: '/monitor/reports/outbound', rowName: (i: number) => `outbound-probe-${i}`,
    createItem: (i: number) => ({ id: `outbound-${i}`, name: `outbound-probe-${i}`, isp: 'Lab ISP', target: '192.0.2.1', target_type: 'icmp', active_str: 'Enabled', latency_ms: 5, packet_loss: 0, health_grade: 'Healthy' }),
  },
];

const probeItem = (name: string) => ({
  id: 'probe-1', name, isp: 'dns', target: '223.5.5.5', target_type: 'ICMP_PING',
  is_active: true, active_str: 'Enabled', status: 'NORMAL', probe_status: 'SUCCESS', sample_quality: 'CURRENT',
});

describe('MonitoringReportsPage requests', () => {
  beforeEach(() => { vi.stubGlobal('fetch', vi.fn()); });
  afterEach(() => { cleanup(); });

  it('coalesces typing and isolates filters when switching reports', async () => {
    const mock = vi.mocked(fetch).mockImplementation(async () => jsonResponse({ items: [], summary: {} }));
    renderReport('/monitor/reports/interfaces', <ReportRouteControls />);
    const input = screen.getByRole('searchbox');
    for (const value of ['r', 'ro', 'rou', 'rout', 'route', 'router']) fireEvent.change(input, { target: { value } });
    await waitFor(() => expect(mock).toHaveBeenCalledTimes(2));
    expect(mock.mock.calls[1][0]).toContain('keyword=router');
    fireEvent.click(screen.getByRole('button', { name: 'Open device report' }));
    await waitFor(() => expect(mock).toHaveBeenCalledTimes(3));
    expect(mock.mock.calls[2][0]).not.toContain('keyword=');
  });

  it('commits Enter once and cancels a pending search on reset', async () => {
    const mock = vi.mocked(fetch).mockImplementation(async () => jsonResponse({ items: [], summary: {} }));
    renderReport('/monitor/reports/devices');
    const input = screen.getByRole('searchbox') as HTMLInputElement;
    fireEvent.change(input, { target: { value: 'edge' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    expect(mock).toHaveBeenCalledTimes(2);
    expect(mock.mock.calls[1][0]).toContain('keyword=edge');
    fireEvent.change(input, { target: { value: 'late' } });
    fireEvent.click(screen.getByRole('button', { name: 'Reset' }));
    expect(input.value).toBe('');
    await new Promise(resolve => setTimeout(resolve, 300));
    expect(mock).toHaveBeenCalledTimes(3);
    expect(mock.mock.calls[2][0]).not.toContain('keyword=');
  });

  it('never opens a partial edit form after probe configuration access is denied', async () => {
    vi.mocked(fetch).mockResolvedValueOnce(jsonResponse({ items: [probeItem('AliDNS')], summary: {} }))
      .mockResolvedValueOnce(new Response(null, { status: 403 }));
    renderReport('/monitor/reports/outbound');
    fireEvent.click(await screen.findByRole('button', { name: 'Edit probe AliDNS' }));
    await screen.findByText(/Failed to load probe configuration/);
    expect(screen.queryByLabelText('Probe Name *')).toBeNull();
  });

  it('keeps data and loading state owned by the latest tab request', async () => {
    const firstRequest = deferred<Response>();
    const secondRequest = deferred<Response>();
    const fetchMock = vi.mocked(fetch).mockReturnValueOnce(firstRequest.promise).mockReturnValueOnce(secondRequest.promise);
    renderReport('/monitor/reports/interfaces', <ReportRouteControls />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: 'Open device report' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    await act(async () => {
      secondRequest.resolve(jsonResponse({
        items: [{ id: 'latest-device', hostname: 'latest-vm', ip_address: '192.0.2.10', vendor: 'vmware', platform: 'vm', site_name: 'Lab', role: 'server', status: 'ONLINE', cpu_usage: null, memory_usage: null, temperature_str: null, risk_level: 'NO_DATA', sample_quality: 'NO_DATA', sample_time: null }],
        summary: { total_devices: 1, avg_cpu: null, avg_mem: null, high_cpu_count: null, high_mem_count: null, sample_quality: 'NO_DATA' },
      }));
      await secondRequest.promise;
    });
    expect(await screen.findByText('latest-vm')).toBeTruthy();
    expect(screen.getAllByText('No data').length).toBeGreaterThan(0);
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);
    await act(async () => {
      firstRequest.resolve(jsonResponse({ items: [{ id: 'stale-interface', hostname: 'stale-interface', max_util: 10 }], summary: { total_interfaces: 1 } }));
      await firstRequest.promise;
    });
    expect(screen.queryByText('stale-interface')).toBeNull();
    expect(screen.queryByText('Loading live telemetry and CMDB metadata…')).toBeNull();
  });

  it('renders a localized permission state for report access denial', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ detail: 'forbidden' }, 403));
    renderReport('/monitor/reports/devices');
    expect(await screen.findByText('You do not have permission to view monitoring reports')).toBeTruthy();
  });

  it('clears cached rows when a refresh is denied by the server', async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ items: [{ id: 'private-row', hostname: 'authorized-core', max_util: 20, sample_quality: 'CURRENT' }], summary: { total_interfaces: 1 } }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'forbidden' }, 403));
    renderReport('/monitor/reports/interfaces');
    expect(await screen.findByText('authorized-core')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByText('You do not have permission to view monitoring reports')).toBeTruthy();
    expect(screen.queryByText('authorized-core')).toBeNull();
  });

  it('keeps the last successful same-query data visible after a refresh error and marks it stale', async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ items: [{ id: 'cached-interface', hostname: 'cached-core', interface_name: 'Gi0/1', max_util: 20, sample_quality: 'CURRENT' }], summary: { total_interfaces: 1 } }))
      .mockResolvedValueOnce(jsonResponse({ detail: 'temporary failure' }, 503));
    renderReport('/monitor/reports/interfaces');
    expect(await screen.findByText('cached-core')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));
    expect(await screen.findByText(/Refresh failed\. Showing the last successful result/)).toBeTruthy();
    expect(screen.getByText('cached-core')).toBeTruthy();
  });

  it('renders interface zero as measured and keeps error and discard rates separate', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({
      items: [{ id: 'partial-port', hostname: 'partial-core', interface_name: 'Gi0/2', oper_status: 'UNKNOWN', admin_status: 'UP', max_util: 0, in_bps: 0, out_bps: null, error_rate_pps: 0, discard_rate_pps: null, utilization_quality: 'PARTIAL', error_rate_quality: 'CURRENT', discard_rate_quality: 'NO_DATA', sample_quality: 'PARTIAL', alert_level: 'NORMAL' }],
      summary: { total_interfaces: 1, eligible_interfaces: 1, complete_interfaces: 0, partial_interfaces: 1, unknown_interfaces: 8, unknown_oper_status_interfaces: 1 },
    }));
    renderReport('/monitor/reports/interfaces');
    expect(await screen.findByText('partial-core')).toBeTruthy();
    expect(screen.getAllByText('0.0%').length).toBeGreaterThan(0);
    expect(screen.getByText('E 0.00 pps')).toBeTruthy();
    expect(screen.getByText('D —')).toBeTruthy();
    expect(screen.getAllByText('Partial').length).toBeGreaterThan(0);
    expect(screen.getByText('1 oper status unknown')).toBeTruthy();
    expect(screen.getByText(/8 quality unknown/)).toBeTruthy();
    expect(screen.queryByText('All UP')).toBeNull();
  });

  it('shows device CPU quality independently and does not turn partial data into normal', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({
      items: [{ id: 'partial-device', hostname: 'partial-sw', status: 'ONLINE', cpu_usage: 0, memory_usage: null, temperature_str: '35 C', risk_level: 'PARTIAL_DATA', sample_quality: 'PARTIAL', metric_quality: { cpu_usage: 'CURRENT', memory_usage: 'NO_DATA', temperature: 'STALE' } }],
      summary: { total_devices: 1, complete_resource_devices: 0, eligible_resource_devices: 1, resource_coverage_pct: 0 },
    }));
    renderReport('/monitor/reports/devices');
    expect(await screen.findByText('partial-sw')).toBeTruthy();
    expect(screen.getAllByText('0.0%').length).toBeGreaterThan(0);
    expect(screen.queryByText('Current')).toBeNull();
    expect(screen.getAllByText('No data').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Stale').length).toBeGreaterThan(0);
    expect(screen.getByText('PARTIAL_DATA')).toBeTruthy();
    expect(screen.queryByText('Normal')).toBeNull();
  });

  it('separates measured ICMP loss from probe failure and never labels the target as a healthy link', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({
      items: [{ id: 'probe-1', name: 'WAN Probe', target_type: 'icmp', active_str: 'Enabled', latency_ms: null, packet_loss: null, probe_failure_pct: 5, attempts: 20, measured_runs: 10, packets_sent: 100, packets_received: 99, execution_error_count: 2, status: 'STALE', probe_status: 'SUCCESS', sample_quality: 'STALE' }],
      summary: { total_probes: 1, avg_packet_loss: null, avg_probe_failure_pct: 5, measured_runs: 10, packets_sent: 100, packets_received: 99, execution_error_count: 2, resource_coverage_pct: 50 },
    }));
    renderReport('/monitor/reports/outbound');
    expect(await screen.findByText('WAN Probe')).toBeTruthy();
    expect(screen.getByText('Measured ICMP loss')).toBeTruthy();
    for (const label of ['Probe failure rate', '5.0%', 'Stale', '100', '99', '50.0%']) expect(screen.getAllByText(label).length).toBeGreaterThan(0);
    expect(screen.getByText('SUCCESS')).toBeTruthy();
    expect(screen.queryByText('Healthy')).toBeNull();
  });

  it('shows missing interface samples as unavailable rather than zero or normal', async () => {
    vi.mocked(fetch).mockResolvedValue(jsonResponse({
      items: [{ id: 'no-sample-port', hostname: 'no-sample-device', vendor: 'vmware', ip_address: '192.0.2.20', site_name: 'Lab', role: 'server', interface_name: 'vmnic0', oper_status: 'UP', speed_str: null, in_bps_str: null, out_bps_str: null, max_util: null, sample_quality: 'NO_DATA', sample_time: null, total_errors: 0, alert_level: 'NORMAL', advice: 'Normal' }],
      summary: { total_interfaces: 1, up_interfaces: 1, down_interfaces: null, high_util_count: null, critical_util_count: null, error_interfaces_count: null, avg_utilization: null, sample_quality: 'NO_DATA', sample_time: null },
    }));
    renderReport('/monitor/reports/interfaces');
    expect(await screen.findByText('no-sample-device')).toBeTruthy();
    expect(screen.getAllByText('No data').length).toBeGreaterThan(0);
    for (const absent of ['0.0%', 'Normal', 'All UP']) expect(screen.queryByText(absent)).toBeNull();
  });

  it.each(paginatedReportCases)('$label uses one consistent 10-row page size and paginates the remaining rows', async ({ path, rowName, createItem }) => {
    const items = Array.from({ length: 21 }, (_, index) => createItem(index));
    vi.mocked(fetch).mockResolvedValue(jsonResponse({ items, summary: { sample_quality: 'GOOD' }, options: { vendors: [], sites: [], roles: [], isps: [] } }));
    const { container } = renderReport(path);
    expect(await screen.findByText(rowName(0))).toBeTruthy();
    await waitFor(() => expect(container.querySelectorAll('tbody tr')).toHaveLength(10));
    expect((screen.getByLabelText('Items per page') as HTMLSelectElement).value).toBe('10');
    expect(screen.getByText('21 records found')).toBeTruthy();
    fireEvent.click(screen.getByTitle('Next page'));
    expect(await screen.findByText(rowName(10))).toBeTruthy();
    await waitFor(() => expect(container.querySelectorAll('tbody tr')).toHaveLength(10));
    fireEvent.click(screen.getByTitle('Next page'));
    expect(await screen.findByText(rowName(20))).toBeTruthy();
    await waitFor(() => expect(container.querySelectorAll('tbody tr')).toHaveLength(1));
  });

  it('supports adding, editing, and deleting outbound probes on /monitor/reports/outbound', async () => {
    const confirmSpy = vi.spyOn(window, 'confirm').mockReturnValue(true);
    const fetchMock = vi.mocked(fetch)
      .mockResolvedValueOnce(jsonResponse({ items: [probeItem('AliDNS')], summary: { total_probes: 1 } }))
      .mockResolvedValueOnce(jsonResponse({ success: true, item: { id: 'probe-2', target_name: 'Cloudflare' } }))
      .mockResolvedValueOnce(jsonResponse({ items: [probeItem('AliDNS')], summary: { total_probes: 1 } }))
      .mockResolvedValueOnce(jsonResponse({ items: [{ id: 'probe-1', target_name: 'AliDNS', host: '223.5.5.5', port: 0, probe_type: 'ICMP_PING', group_name: 'dns', timeout_ms: 2000, enabled: true }] }))
      .mockResolvedValueOnce(jsonResponse({ success: true, item: { id: 'probe-1', target_name: 'AliDNS-Updated' } }))
      .mockResolvedValueOnce(jsonResponse({ items: [probeItem('AliDNS-Updated')], summary: { total_probes: 1 } }))
      .mockResolvedValueOnce(jsonResponse({ success: true, id: 'probe-1' }))
      .mockResolvedValueOnce(jsonResponse({ items: [], summary: { total_probes: 0 } }));
    renderReport('/monitor/reports/outbound');
    expect(await screen.findByText('AliDNS')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Add Probe' }));
    fireEvent.change(screen.getByLabelText('Probe Name *'), { target: { value: 'Cloudflare' } });
    fireEvent.change(screen.getByLabelText('Target Host *'), { target: { value: '1.1.1.1' } });
    fireEvent.click(screen.getByRole('dialog').querySelector('button[type="submit"]')!);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/monitoring/outbound-targets', expect.objectContaining({ method: 'POST' })));
    expect(await screen.findByText('Probe "Cloudflare" created')).toBeTruthy();
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    fireEvent.click(screen.getByRole('button', { name: 'Edit probe AliDNS' }));
    fireEvent.change(await screen.findByLabelText('Probe Name *'), { target: { value: 'AliDNS-Updated' } });
    fireEvent.click(screen.getByRole('button', { name: 'Save Changes' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/monitoring/outbound-targets/probe-1', expect.objectContaining({ method: 'PATCH' })));
    expect(await screen.findByText('Probe "AliDNS-Updated" updated')).toBeTruthy();
    expect(await screen.findByText('AliDNS-Updated')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Delete probe AliDNS-Updated' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith('/api/monitoring/outbound-targets/probe-1', expect.objectContaining({ method: 'DELETE' })));
    confirmSpy.mockRestore();
  });
});
