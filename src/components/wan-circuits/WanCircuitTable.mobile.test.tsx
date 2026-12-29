import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { WanCircuitTable } from './WanCircuitTable';
import type { WanCircuitItem } from '../../types/wan-circuits';

const mockMatchMedia = (matches: boolean) => {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
    configurable: true,
    value: vi.fn().mockImplementation((query: string) => ({
      matches,
      media: query,
      onchange: null,
      addListener: vi.fn(),
      removeListener: vi.fn(),
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })),
  });
};

const sampleCircuit: WanCircuitItem = {
  id: 'wan-1',
  link_name: 'HQ-Shanghai DIA',
  circuit_number: 'CT-001',
  site_id: 'site-1',
  site_name: 'HQ Campus',
  device_id: 'dev-1',
  interface_id: 'if-1',
  interface_name: 'Gi0/0/1',
  if_index: 1,
  provider: 'China Telecom',
  link_type: 'DIA',
  service_type: 'dia',
  business_purpose: 'internet_access',
  link_role: 'primary',
  direction_mode: 'normal',
  collection_interval_sec: 60,
  timezone: 'Asia/Shanghai',
  enabled: true,
  health_status: 'healthy',
  download_bps: 50_000_000,
  upload_bps: 20_000_000,
  contracted_download_bps: 100_000_000,
  contracted_upload_bps: 100_000_000,
  endpoints: [
    { side: 'A', endpoint_type: 'managed', site_id: 'site-1', device_id: 'dev-1', interface_id: 'if-1', endpoint_name: 'Gi0/0/1', counter_orientation: 'normal', measurement_scope: 'shared_interface' },
    { side: 'Z', endpoint_type: 'unmanaged', site_id: 'site-1', endpoint_name: 'Carrier handoff', counter_orientation: 'normal', measurement_scope: 'dedicated' },
  ],
};

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
});

describe('WanCircuitTable responsive rendering', () => {
  it('renders MobileCard list instead of a table on <768px viewports', () => {
    mockMatchMedia(true);
    const onSelect = vi.fn();
    const onEdit = vi.fn();
    const onDelete = vi.fn();

    const { container } = render(
      <WanCircuitTable
        items={[sampleCircuit]}
        language="zh"
        canEdit
        onSelect={onSelect}
        onEdit={onEdit}
        onDelete={onDelete}
      />,
    );

    expect(container.querySelector('table')).toBeNull();
    expect(container.querySelectorAll('article').length).toBe(1);
    expect(screen.getByText('HQ-Shanghai DIA')).toBeTruthy();
    expect(screen.getByText('共享接口')).toBeTruthy();
    expect(screen.getByText(/100 Mbps/)).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '编辑线路' }));
    expect(onEdit).toHaveBeenCalledWith(sampleCircuit);
    expect(onSelect).not.toHaveBeenCalled();

    fireEvent.click(screen.getByRole('button', { name: '删除线路' }));
    expect(onDelete).toHaveBeenCalledWith(sampleCircuit);
  });

  it('keeps the desktop table on >=768px viewports', () => {
    mockMatchMedia(false);

    const { container } = render(
      <WanCircuitTable
        items={[sampleCircuit]}
        language="zh"
        canEdit={false}
        onSelect={vi.fn()}
        onEdit={vi.fn()}
        onDelete={vi.fn()}
      />,
    );

    expect(container.querySelector('table')).not.toBeNull();
    expect(container.querySelectorAll('article').length).toBe(0);
    expect(screen.getByText('HQ-Shanghai DIA')).toBeTruthy();
  });
});
