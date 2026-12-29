import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { OdfTrayPortMatrix } from './OdfTrayPortMatrix';
import { PortDetailDrawer, type PortEditFormState } from './PortDetailDrawer';
import { SafeDeleteFrameModal } from './SafeDeleteFrameModal';
import type { OdfFrameSummary, OdfPortRecord, OdfTraySummary } from './odfUtils';

vi.mock('../../hooks/useSystem', () => ({
  useSystem: () => ({ hasModule: () => false, isExpiredReadonly: false }),
}));

const mockMatchMedia = (matches: boolean) => {
  Object.defineProperty(window, 'matchMedia', {
    writable: true,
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

const samplePort: OdfPortRecord = {
  id: 'p-1',
  frame_id: 'f-1',
  tray_id: 't-1',
  tray_no: 1,
  tray_code: 'A01',
  port_no: 1,
  port_code: 'A01-01',
  status: 'occupied',
  allocation_state: 'occupied',
  fault_flag: false,
  fault_reason: '',
  signal_status: 'unmonitored',
  fiber_type: 'OS2',
  connector_type: 'LC/UPC',
  a_device_id: 'dev-1',
  a_device_name: 'CORE-SW-01',
  a_interface_name: 'GE1/0/1',
  a_rack_name: 'R01',
  z_endpoint_type: 'device',
  z_device_id: '',
  z_device_name: 'AGG-SW-01',
  z_interface_name: 'GE1/0/2',
  z_odf_frame_id: '',
  z_odf_port_code: '',
  z_peer_label: '',
  cable_tag: 'CAB-01',
  circuit_id: 'CIR-01',
  attenuation_db: 0.8,
  remarks: '',
};

const sampleTray: OdfTraySummary = {
  id: 't-1',
  tray_no: 1,
  tray_code: 'A01',
  label: 'Main',
  port_count: 12,
  fiber_mode: 'OS2',
  connector_type: 'LC/UPC',
  occupied_count: 1,
  reserved_count: 0,
  fault_count: 0,
  idle_count: 11,
  ports: [samplePort],
};

const sampleFrame: OdfFrameSummary = {
  id: 'f-1',
  site_id: 's-1',
  site_code: 'SITE-1',
  site_name: 'HQ',
  site_label: 'HQ',
  frame_code: 'ODF-01',
  name: 'ODF-01',
  vendor: 'Huawei',
  model: 'GPX147',
  floor: '1F',
  room: 'Core',
  row: 'A',
  rack_id: '',
  tray_count: 1,
  ports_per_tray: 12,
  total_cores: 12,
  occupied_cores: 1,
  reserved_cores: 0,
  fault_cores: 0,
  idle_cores: 11,
  allocatable_cores: 11,
  utilization_pct: 8.3,
  connector_type: 'LC/UPC',
  fiber_mode: 'OS2',
  status: 'active',
  remarks: '',
  trays: [sampleTray],
  active_links: [samplePort],
};

const defaultForm: PortEditFormState = {
  allocation_status: 'occupied',
  is_fault: false,
  fault_reason: '',
  fiber_type: 'OS2',
  connector_type: 'LC/UPC',
  a_device_id: '',
  a_device_name: '',
  a_interface_name: '',
  a_rack_name: '',
  z_endpoint_type: 'device',
  z_device_id: '',
  z_device_name: '',
  z_interface_name: '',
  z_odf_frame_id: '',
  z_odf_port_code: '',
  z_peer_label: '',
  cable_tag: '',
  circuit_id: '',
  attenuation_db: '',
  remarks: '',
  pair_next: false,
};

describe('Batch 5 OdfManagement mobile adaptation (<768px)', () => {
  beforeEach(() => {
    mockMatchMedia(true);
  });

  afterEach(() => {
    cleanup();
  });

  it('renders OdfTrayPortMatrix with responsive 3->6 column grid', () => {
    const { container } = render(
      <OdfTrayPortMatrix
        frameDetail={sampleFrame}
        tray={sampleTray}
        matrixTheme="light"
        onToggleTheme={vi.fn()}
        onBackToOverview={vi.fn()}
        onSelectTray={vi.fn()}
        onSelectPort={vi.fn()}
        zh
      />,
    );
    expect(container.querySelector('.grid-cols-3.sm\\:grid-cols-6')).toBeTruthy();
  });

  it('renders PortDetailDrawer inside MobileBottomSheet on mobile viewports', () => {
    const onClose = vi.fn();
    render(
      <PortDetailDrawer
        port={samplePort}
        frameDetail={sampleFrame}
        activeTray={sampleTray}
        frames={[sampleFrame]}
        devices={[]}
        aInterfaces={[]}
        zInterfaces={[]}
        loadingAInterfaces={false}
        loadingZInterfaces={false}
        onSearchRemoteDevices={vi.fn(async () => [])}
        mode="view"
        onModeChange={vi.fn()}
        form={defaultForm}
        onFormChange={vi.fn()}
        saving={false}
        onSave={vi.fn(async () => {})}
        onRelease={vi.fn(async () => {})}
        onToggleFault={vi.fn(async () => {})}
        onTracePort={vi.fn()}
        onClose={onClose}
        zh
      />,
    );
    expect(screen.getByRole('dialog')).toBeTruthy();
    expect(screen.getByText('A01-01')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('关闭端子详情'));
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('renders SafeDeleteFrameModal with responsive grid and 92dvh cap', () => {
    const { container } = render(
      <SafeDeleteFrameModal
        frame={sampleFrame}
        deleting={false}
        deleteError={null}
        onConfirm={vi.fn(async () => {})}
        onClose={vi.fn()}
        zh
      />,
    );
    expect(container.querySelector('.grid-cols-1.sm\\:grid-cols-3')).toBeTruthy();
    expect(container.querySelector('.max-h-\\[92dvh\\]')).toBeTruthy();
  });
});
