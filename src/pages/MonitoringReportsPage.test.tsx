import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter, useNavigate } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import MonitoringReportsPage from './MonitoringReportsPage';

const deferred = <T,>() => {
  let resolve!: (value: T) => void;
  const promise = new Promise<T>((resolvePromise) => {
    resolve = resolvePromise;
  });
  return { promise, resolve };
};

const response = (data: unknown, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  json: vi.fn().mockResolvedValue(data),
}) as unknown as Response;

const ReportRouteControls = () => {
  const navigate = useNavigate();
  return <button type="button" onClick={() => navigate('/monitor/reports/devices')}>Open device report</button>;
};

const paginatedReportCases = [
  {
    label: 'interface report',
    path: '/monitor/reports/interfaces',
    rowName: (index: number) => `interface-device-${index}`,
    createItem: (index: number) => ({
      id: `interface-${index}`,
      hostname: `interface-device-${index}`,
      vendor: 'Cisco',
      ip_address: `192.0.2.${index + 1}`,
      site_name: 'Lab',
      role: 'core',
      interface_name: `GigabitEthernet0/0/${index}`,
      oper_status: 'UP',
      speed_str: '1 Gbps',
      in_bps_str: '1 kb/s',
      out_bps_str: '1 kb/s',
      max_util: 10,
      total_errors: 0,
      alert_level: 'NORMAL',
      advice: 'Normal',
      sample_quality: 'GOOD',
    }),
  },
  {
    label: 'device report',
    path: '/monitor/reports/devices',
    rowName: (index: number) => `device-host-${index}`,
    createItem: (index: number) => ({
      id: `device-${index}`,
      hostname: `device-host-${index}`,
      vendor: 'Cisco',
      platform: 'cisco_ios',
      ip_address: `192.0.2.${index + 1}`,
      site_name: 'Lab',
      role: 'core',
      status: 'ONLINE',
      cpu_usage: 10,
      memory_usage: 20,
      temperature_str: '40 °C',
      risk_level: 'NORMAL',
      advice: 'Normal',
      sample_quality: 'GOOD',
    }),
  },
  {
    label: 'outbound report',
    path: '/monitor/reports/outbound',
    rowName: (index: number) => `outbound-probe-${index}`,
    createItem: (index: number) => ({
      id: `outbound-${index}`,
      name: `outbound-probe-${index}`,
      isp: 'Lab ISP',
      target: '192.0.2.1',
      target_type: 'icmp',
      active_str: 'Enabled',
      latency_ms: 5,
      packet_loss: 0,
      health_grade: 'Healthy',
    }),
  },
];

describe('MonitoringReportsPage requests', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
  });

  afterEach(() => {
    cleanup();
  });

  it('keeps data and loading state owned by the latest tab request', async () => {
    const firstRequest = deferred<Response>();
    const secondRequest = deferred<Response>();
    const fetchMock = vi.mocked(fetch);
    fetchMock.mockReturnValueOnce(firstRequest.promise).mockReturnValueOnce(secondRequest.promise);

    render(
      <MemoryRouter initialEntries={['/monitor/reports/interfaces']}>
        <ReportRouteControls />
        <MonitoringReportsPage language="en" />
      </MemoryRouter>,
    );

    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: 'Open device report' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));

    await act(async () => {
      secondRequest.resolve(response({
        items: [{
          id: 'latest-device', hostname: 'latest-vm', ip_address: '192.0.2.10', vendor: 'vmware', platform: 'vm',
          site_name: 'Lab', role: 'server', status: 'ONLINE', cpu_usage: null, memory_usage: null,
          temperature_str: null, risk_level: 'NO_DATA', sample_quality: 'NO_DATA', sample_time: null,
        }],
        summary: { total_devices: 1, avg_cpu: null, avg_mem: null, high_cpu_count: null, high_mem_count: null, sample_quality: 'NO_DATA' },
      }));
      await secondRequest.promise;
    });

    expect(await screen.findByText('latest-vm')).toBeTruthy();
    expect(screen.getAllByText('No data').length).toBeGreaterThan(0);
    expect(screen.getAllByText('—').length).toBeGreaterThan(0);

    await act(async () => {
      firstRequest.resolve(response({
        items: [{ id: 'stale-interface', hostname: 'stale-interface', max_util: 10 }],
        summary: { total_interfaces: 1 },
      }));
      await firstRequest.promise;
    });

    expect(screen.queryByText('stale-interface')).toBeNull();
    expect(screen.queryByText('Loading live telemetry and CMDB metadata…')).toBeNull();
  });

  it('renders a localized permission state for report access denial', async () => {
    vi.mocked(fetch).mockResolvedValue(response({ detail: 'forbidden' }, 403));

    render(
      <MemoryRouter initialEntries={['/monitor/reports/devices']}>
        <MonitoringReportsPage language="en" />
      </MemoryRouter>,
    );

    expect(await screen.findByText('You do not have permission to view monitoring reports')).toBeTruthy();
  });

  it('clears cached rows when a refresh is denied by the server', async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(response({
        items: [{ id: 'private-row', hostname: 'authorized-core', max_util: 20, sample_quality: 'CURRENT' }],
        summary: { total_interfaces: 1 },
      }))
      .mockResolvedValueOnce(response({ detail: 'forbidden' }, 403));

    render(
      <MemoryRouter initialEntries={['/monitor/reports/interfaces']}>
        <MonitoringReportsPage language="en" />
      </MemoryRouter>,
    );

    expect(await screen.findByText('authorized-core')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    expect(await screen.findByText('You do not have permission to view monitoring reports')).toBeTruthy();
    expect(screen.queryByText('authorized-core')).toBeNull();
  });

  it('keeps the last successful same-query data visible after a refresh error and marks it stale', async () => {
    vi.mocked(fetch)
      .mockResolvedValueOnce(response({
        items: [{ id: 'cached-interface', hostname: 'cached-core', interface_name: 'Gi0/1', max_util: 20, sample_quality: 'CURRENT' }],
        summary: { total_interfaces: 1 },
      }))
      .mockResolvedValueOnce(response({ detail: 'temporary failure' }, 503));

    render(
      <MemoryRouter initialEntries={['/monitor/reports/interfaces']}>
        <MonitoringReportsPage language="en" />
      </MemoryRouter>,
    );

    expect(await screen.findByText('cached-core')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }));

    expect(await screen.findByText(/Refresh failed\. Showing the last successful result/)).toBeTruthy();
    expect(screen.getByText('cached-core')).toBeTruthy();
  });

  it('renders interface zero as measured and keeps error and discard rates separate', async () => {
    vi.mocked(fetch).mockResolvedValue(response({
      items: [{
        id: 'partial-port', hostname: 'partial-core', interface_name: 'Gi0/2', oper_status: 'UNKNOWN', admin_status: 'UP',
        max_util: 0, in_bps: 0, out_bps: null, error_rate_pps: 0, discard_rate_pps: null,
        utilization_quality: 'PARTIAL', error_rate_quality: 'CURRENT', discard_rate_quality: 'NO_DATA',
        sample_quality: 'PARTIAL', alert_level: 'NORMAL',
      }],
      summary: {
        total_interfaces: 1, eligible_interfaces: 1, complete_interfaces: 0, partial_interfaces: 1,
        unknown_interfaces: 8, unknown_oper_status_interfaces: 1,
      },
    }));

    render(
      <MemoryRouter initialEntries={['/monitor/reports/interfaces']}>
        <MonitoringReportsPage language="en" />
      </MemoryRouter>,
    );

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
    vi.mocked(fetch).mockResolvedValue(response({
      items: [{
        id: 'partial-device', hostname: 'partial-sw', status: 'ONLINE', cpu_usage: 0, memory_usage: null,
        temperature_str: '35 C', risk_level: 'PARTIAL_DATA', sample_quality: 'PARTIAL',
        metric_quality: { cpu_usage: 'CURRENT', memory_usage: 'NO_DATA', temperature: 'STALE' },
      }],
      summary: { total_devices: 1, complete_resource_devices: 0, eligible_resource_devices: 1, resource_coverage_pct: 0 },
    }));

    render(
      <MemoryRouter initialEntries={['/monitor/reports/devices']}>
        <MonitoringReportsPage language="en" />
      </MemoryRouter>,
    );

    expect(await screen.findByText('partial-sw')).toBeTruthy();
    expect(screen.getAllByText('0.0%').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Current').length).toBeGreaterThan(0);
    expect(screen.getByText('PARTIAL_DATA')).toBeTruthy();
    expect(screen.queryByText('Normal')).toBeNull();
  });

  it('separates measured ICMP loss from probe failure and never labels the target as a healthy link', async () => {
    vi.mocked(fetch).mockResolvedValue(response({
      items: [{
        id: 'probe-1', name: 'WAN Probe', target_type: 'icmp', active_str: 'Enabled', latency_ms: null,
        packet_loss: null, probe_failure_pct: 5, attempts: 20, measured_runs: 10, packets_sent: 100,
        packets_received: 99, execution_error_count: 2, status: 'STALE', probe_status: 'SUCCESS', sample_quality: 'STALE',
      }],
      summary: { total_probes: 1, avg_packet_loss: null, avg_probe_failure_pct: 5, measured_runs: 10, packets_sent: 100, packets_received: 99, execution_error_count: 2, resource_coverage_pct: 50 },
    }));

    render(
      <MemoryRouter initialEntries={['/monitor/reports/outbound']}>
        <MonitoringReportsPage language="en" />
      </MemoryRouter>,
    );

    expect(await screen.findByText('WAN Probe')).toBeTruthy();
    expect(screen.getByText('Measured ICMP loss')).toBeTruthy();
    expect(screen.getAllByText('Probe failure rate').length).toBeGreaterThan(0);
    expect(screen.getAllByText('5.0%').length).toBeGreaterThan(0);
    expect(screen.getAllByText('Stale').length).toBeGreaterThan(0);
    expect(screen.getAllByText('100').length).toBeGreaterThan(0);
    expect(screen.getAllByText('99').length).toBeGreaterThan(0);
    expect(screen.getByText('SUCCESS')).toBeTruthy();
    expect(screen.getAllByText('50.0%').length).toBeGreaterThan(0);
    expect(screen.queryByText('Healthy')).toBeNull();
  });

  it('shows missing interface samples as unavailable rather than zero or normal', async () => {
    vi.mocked(fetch).mockResolvedValue(response({
      items: [{
        id: 'no-sample-port', hostname: 'no-sample-device', vendor: 'vmware', ip_address: '192.0.2.20',
        site_name: 'Lab', role: 'server', interface_name: 'vmnic0', oper_status: 'UP', speed_str: null,
        in_bps_str: null, out_bps_str: null, max_util: null, sample_quality: 'NO_DATA', sample_time: null,
        total_errors: 0, alert_level: 'NORMAL', advice: 'Normal',
      }],
      summary: {
        total_interfaces: 1, up_interfaces: 1, down_interfaces: null, high_util_count: null,
        critical_util_count: null, error_interfaces_count: null, avg_utilization: null,
        sample_quality: 'NO_DATA', sample_time: null,
      },
    }));

    render(
      <MemoryRouter initialEntries={['/monitor/reports/interfaces']}>
        <MonitoringReportsPage language="en" />
      </MemoryRouter>,
    );

    expect(await screen.findByText('no-sample-device')).toBeTruthy();
    expect(screen.getAllByText('No data').length).toBeGreaterThan(0);
    expect(screen.queryByText('0.0%')).toBeNull();
    expect(screen.queryByText('Normal')).toBeNull();
    expect(screen.queryByText('All UP')).toBeNull();
  });

  it.each(paginatedReportCases)(
    '$label uses one consistent 10-row page size and paginates the remaining rows',
    async ({ path, rowName, createItem }) => {
      const items = Array.from({ length: 21 }, (_, index) => createItem(index));
      vi.mocked(fetch).mockResolvedValue(response({
        items,
        summary: { sample_quality: 'GOOD' },
        options: { vendors: [], sites: [], roles: [], isps: [] },
      }));

      const { container } = render(
        <MemoryRouter initialEntries={[path]}>
          <MonitoringReportsPage language="en" />
        </MemoryRouter>,
      );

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
    },
  );
});
