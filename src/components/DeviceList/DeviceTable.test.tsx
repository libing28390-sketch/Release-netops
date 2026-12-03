import type { ComponentProps } from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../../types';
import DeviceTable from './DeviceTable';
import { DEFAULT_COLUMNS } from './deviceColumns';

afterEach(() => cleanup());

const sampleDevice = {
  id: 'device-1',
  hostname: 'S6850-6',
  asset_tag: 'NET-BJ-00112',
  ip_address: '10.254.0.6',
  device_category: 'switch',
  role: 'access',
  connection_method: 'ssh',
  vendor: 'H3C',
  platform: 'h3c_comware',
  model: 'S6800',
  version: '7.1.070',
  status: 'online',
  health_status: 'healthy',
  compliance: 'unknown',
  lifecycle_status: 'production',
  sn: '',
  uptime: '',
  site: 'WH-DC-02',
  rack: 'internal-rack-id',
  rack_id: 'internal-rack-id',
  rack_code: 'RACK-CODE-01',
  rack_name: 'WH-DC-02-R01',
  rack_unit: 'U16',
} as unknown as Device;

function renderTable(overrides: Partial<ComponentProps<typeof DeviceTable>> = {}) {
  const onShowDetails = vi.fn();
  const props: ComponentProps<typeof DeviceTable> = {
    rows: [sampleDevice],
    loading: false,
    language: 'zh',
    sortConfig: null,
    onSort: () => {},
    selectedIds: [],
    onSelectChange: () => {},
    onShowDetails,
    onManage: () => {},
    onTestConnection: () => {},
    deviceConnectionChecks: {},
    connectionTestingDeviceId: null,
    columns: DEFAULT_COLUMNS,
    exportData: async () => ({ headers: [], rows: [] }),
    ...overrides,
  };
  return { ...render(<DeviceTable {...props} />), onShowDetails };
}

describe('network device table core columns', () => {
  it('fits core columns to the available table width and hides secondary platform diagnostics', () => {
    renderTable({ columns: { ...DEFAULT_COLUMNS, rack: true } });
    const table = screen.getByRole('table');

    expect(table.className).toContain('w-full');
    expect(table.className).not.toContain('2200px');
    expect(within(table).getByRole('columnheader', { name: '设备名称' })).toBeTruthy();
    expect(within(table).getByRole('columnheader', { name: '管理 IP' })).toBeTruthy();
    expect(within(table).queryByRole('columnheader', { name: 'CPU' })).toBeNull();
    expect(within(table).queryByRole('columnheader', { name: '内存' })).toBeNull();
    expect(within(table).queryByRole('columnheader', { name: '平台' })).toBeNull();
    expect(within(table).queryByText('h3c_comware')).toBeNull();

    expect(within(table).getByRole('cell', { name: 'WH-DC-02-R01' })).toBeTruthy();
    expect(within(table).queryByText('internal-rack-id')).toBeNull();
  });

  it('opens device detail from a row with the normalized rack name intact', () => {
    const { onShowDetails } = renderTable();

    fireEvent.click(screen.getByText('S6850-6'));

    expect(onShowDetails).toHaveBeenCalledWith(sampleDevice);
  });

  it('shows unknown device availability, active alert count, and collection freshness as separate facts', () => {
    const device = {
      ...sampleDevice,
      status: 'pending',
      availability_status: 'unknown',
      health_status: 'unknown',
      open_alert_count: 2,
      critical_open_alerts: 1,
      collection_status: 'stale',
      collection_last_success_at: '2026-12-01T23:45:00Z',
    } as Device;
    renderTable({ rows: [device] });

    const row = screen.getByRole('row', { name: /S6850-6/ });
    expect(within(row).getAllByText('未知')).toHaveLength(2);
    expect(within(row).getByText('2 告警')).toBeTruthy();
    expect(within(row).getByText(/采集 已过期/)).toBeTruthy();
    expect(within(row).getByTitle(/2026-12-01T23:45:00Z/)).toBeTruthy();
  });

  it('does not turn missing health or collection data into a zero score or healthy state', () => {
    const device = {
      ...sampleDevice,
      status: 'pending',
      availability_status: 'unknown',
      health_status: 'unknown',
      health_score_available: false,
      health_score: null,
      open_alert_count: null,
      collection_status: 'unknown',
      collection_last_success_at: null,
    } as Device;
    renderTable({ rows: [device] });

    const row = screen.getByRole('row', { name: /S6850-6/ });
    expect(within(row).getAllByText('未知')).toHaveLength(2);
    expect(within(row).queryByText(/0 告警/)).toBeNull();
    expect(within(row).queryByText(/健康/)).toBeNull();
    expect(within(row).getByText(/暂无成功时间/)).toBeTruthy();
  });

  it('marks an unconfirmed hardware model explicitly', () => {
    renderTable({ rows: [{ ...sampleDevice, model: '' } as Device] });

    expect(screen.getByText('待核验')).toBeTruthy();
  });

  it('keeps the actions column available while horizontal scrolling the core fields', () => {
    renderTable();
    const table = screen.getByRole('table');
    expect(table.className).toContain('min-w-[1260px]');
    expect(screen.getByRole('columnheader', { name: '操作' }).className).toContain('sticky');
    expect(screen.getByRole('button', { name: '管理 / 配置' }).closest('td')?.className).toContain('sticky');
  });

  it('shows aligned loading and empty states using the visible column count', () => {
    const loadingView = renderTable({ rows: [], loading: true });
    const loadingCell = screen.getByText('加载中…').closest('td');
    expect(loadingCell?.colSpan).toBe(2 + Object.values(DEFAULT_COLUMNS).filter(Boolean).length);
    loadingView.unmount();

    renderTable({ rows: [], loading: false });
    const emptyCell = screen.getByText('没有匹配的设备').closest('td');
    expect(emptyCell?.colSpan).toBe(2 + Object.values(DEFAULT_COLUMNS).filter(Boolean).length);
  });
});
