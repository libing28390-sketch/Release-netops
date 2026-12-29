import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import AssetManagementTab from './index';
import { AssetImportValidationModal } from './components/AssetImportValidationModal';
import { jsonResponse, stubFetchRoutes } from '../../test/http';

vi.mock('../../hooks/useSystem', () => ({
  useSystem: () => ({
    systemInfo: {
      license: {
        valid: true,
        tier: 'commercial',
        effective_state: 'active',
        modules: ['cmdb', 'dcim', 'monitoring', 'pam', 'terminal_basic', 'config_basic'],
      },
    },
    loading: false,
    error: null,
    hasModule: () => true,
    isReadOnlyModule: () => false,
    isMinimalRecovery: false,
    isExpiredReadonly: false,
    effectiveState: 'active',
  }),
}));

vi.mock('../../components/PageHero', () => ({
  default: ({ title }: { title: string }) => <h1>{title}</h1>,
}));

const sampleAsset = {
  id: 'asset-1',
  asset_type: 'network_device',
  asset_tag: 'AST-CORE-01',
  hostname: 'CORE-SW-01',
  management_ip: '10.10.0.1',
  vendor: 'Huawei',
  model: 'S6730',
  site_name: 'HQ-DC',
  rack: 'R01',
  rack_unit: '10',
  lifecycle_status: 'production',
  online_status: 'online',
  tags: [],
};

describe('AssetManagement mobile adaptation (<768px)', () => {
  const origMatchMedia = window.matchMedia;

  beforeEach(() => {
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('max-width: 767px'),
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
      })),
    });
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/assets/summary') {
        return jsonResponse({ total: 1, critical: 0, major: 0, warning: 0, healthy: 1 });
      }
      if (parsed.pathname === '/api/assets') {
        return jsonResponse({ items: [sampleAsset], total: 1 });
      }
      if (parsed.pathname.includes('/tags/definitions')) {
        return jsonResponse({ success: true, data: [] });
      }
      return jsonResponse({ items: [], data: [] });
    });
  });

  afterEach(() => {
    cleanup();
    Object.defineProperty(window, 'matchMedia', { writable: true, value: origMatchMedia });
    vi.restoreAllMocks();
  });

  it('renders mobile asset cards without a table and hides column settings below 768px', async () => {
    render(<AssetManagementTab language="en" t={(k) => k} currentUser={{ role: 'Administrator' }} />);

    const titleEl = await screen.findByText('CORE-SW-01');
    const card = titleEl.closest('article')!;
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.queryByRole('button', { name: 'Columns' })).toBeNull();
    expect(within(card).getByText('10.10.0.1')).toBeTruthy();
    expect(within(card).getByText('AST-CORE-01')).toBeTruthy();
    expect(within(card).getByText('Huawei S6730')).toBeTruthy();
    expect(within(card).getByText('HQ-DC · R01 · U10')).toBeTruthy();
  });

  it('renders missing racks as mobile cards inside AssetImportValidationModal below 768px', () => {
    const onConfirm = vi.fn();
    render(
      <AssetImportValidationModal
        isOpen
        onClose={vi.fn()}
        language="en"
        missingRacks={[{ datacenter: 'HQ-DC', rack: 'RACK-X9', rowCount: 3 }]}
        existingRacks={[{ id: 'r-1', site_name: 'HQ-DC', name: 'RACK-A1', total_u: 42 }]}
        onConfirm={onConfirm}
        saving={false}
      />,
    );

    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('RACK-X9')).toBeTruthy();
    expect(screen.getByText('3 devices')).toBeTruthy();
    fireEvent.change(screen.getByRole('combobox', { name: 'Resolution for RACK-X9' }), {
      target: { value: 'unplaced' },
    });
    fireEvent.click(screen.getByRole('button', { name: 'Confirm & Proceed' }));
    expect(onConfirm).toHaveBeenCalledWith({ 'HQ-DC|RACK-X9': { action: 'unplaced', targetRack: undefined } });
  });
});
