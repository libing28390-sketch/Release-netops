import React from 'react';
import { cleanup, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import InventoryDevicesTab from './InventoryDevicesTab';
import { useInventoryStore } from '../store/inventoryStore';

const response = (payload: unknown) => ({
  ok: true,
  status: 200,
  json: vi.fn().mockResolvedValue(payload),
}) as unknown as Response;

const props = {
  handleImport: vi.fn(),
  handleExport: vi.fn(),
  handleShowDetails: vi.fn(),
  handleTestConnection: vi.fn(),
  deviceConnectionChecks: {},
  connectionTestingDeviceId: null,
  setShowEditModal: vi.fn(),
  setEditingDevice: vi.fn(),
  setEditForm: vi.fn(),
  setSelectedDevice: vi.fn(),
  setActiveTab: vi.fn(),
  onRefresh: vi.fn(),
  language: 'zh',
  currentUserRole: 'Administrator',
  t: (key: string) => key,
};

describe('InventoryDevicesTab homepage drilldown filters', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    useInventoryStore.setState(useInventoryStore.getInitialState());
    fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith('/api/devices?')) {
        return Promise.resolve(response({ items: [], total: 0, status_counts: {}, health_counts: {} }));
      }
      if (url === '/api/tags/definitions') return Promise.resolve(response({ success: true, data: [] }));
      return Promise.resolve(response({}));
    });
    vi.stubGlobal('fetch', fetchMock);
  });

  afterEach(() => {
    cleanup();
    useInventoryStore.setState(useInventoryStore.getInitialState());
    vi.unstubAllGlobals();
  });

  it('applies the exact site ID and offline status from the homepage link', async () => {
    render(
      <MemoryRouter initialEntries={['/assets/network-devices?status=offline&site_id=site-a&site_name=WH-DC-01']}>
        <InventoryDevicesTab {...props} />
      </MemoryRouter>,
    );

    expect(screen.getByText('站点：WH-DC-01')).toBeTruthy();
    await waitFor(() => {
      const request = fetchMock.mock.calls.find(([input]) => String(input).startsWith('/api/devices?'));
      expect(request).toBeTruthy();
      const url = new URL(String(request?.[0]), window.location.origin);
      expect(url.searchParams.get('site_id')).toBe('site-a');
      expect(url.searchParams.get('status')).toBe('offline');
    });
  });
});
