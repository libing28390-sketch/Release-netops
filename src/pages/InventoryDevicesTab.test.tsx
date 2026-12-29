import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import InventoryDevicesTab from './InventoryDevicesTab';
import { useInventoryStore } from '../store/inventoryStore';

const response = (payload: unknown, ok = true, status = 200) => ({ ok, status, json: vi.fn().mockResolvedValue(payload) }) as unknown as Response;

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
  afterEach(() => { cleanup(); useInventoryStore.setState(useInventoryStore.getInitialState()); vi.unstubAllGlobals(); });
  it('requests quick filters before pagination', async () => {
    render(<MemoryRouter><InventoryDevicesTab {...props} /></MemoryRouter>);
    fireEvent.click(screen.getByRole('button', { name: /离线设备/ }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).includes('quick_filter=offline'))).toBe(true));
  });
  it('applies the exact site ID and offline status from the homepage link', async () => {
    render( <MemoryRouter initialEntries={['/assets/network-devices?status=offline&site_id=site-a&site_name=WH-DC-01']}> <InventoryDevicesTab {...props} /> </MemoryRouter>,);
    expect(screen.getByText('站点：WH-DC-01')).toBeTruthy();
    await waitFor(() => {
      const request = fetchMock.mock.calls.find(([input]) => String(input).startsWith('/api/devices?'));
      expect(request).toBeTruthy();
      const url = new URL(String(request?.[0]), window.location.origin);
      expect(url.searchParams.get('site_id')).toBe('site-a');
      expect(url.searchParams.get('status')).toBe('offline');
    });
  });

  it('refetches when inventorySiteIdFilter changes and hides batch write actions for Viewer', async () => {
    useInventoryStore.setState({ selectedDeviceIds: ['dev-1'] });
    render(<MemoryRouter><InventoryDevicesTab {...props} currentUserRole="Viewer" /></MemoryRouter>);
    await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => String(u).startsWith('/api/devices?'))).toBe(true));
    expect(screen.queryByRole('button', { name: '批量标签' })).toBeNull();
    expect(screen.queryByRole('button', { name: '批量平台' })).toBeNull();
    expect(screen.queryByRole('button', { name: '批量连通检查' })).toBeNull();
    useInventoryStore.getState().setInventorySiteIdFilter('site-new');
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([u]) => String(u).includes('site_id=site-new'))).toBe(true);
    });
  });

  it('surfaces errors when batch tag apply fails', async () => {
    fetchMock.mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith('/api/devices?')) {
        return Promise.resolve(response({ items: [{ id: 'dev-1', hostname: 'sw-1', ip_address: '10.0.0.1', status: 'online' }], total: 1, status_counts: { online: 1 }, health_counts: { healthy: 1, warning: 0, staging_maintenance: 0 } }));
      }
      if (url === '/api/tags/definitions') {
        return Promise.resolve(response({ success: true, data: [{ id: 'tag-1', category: 'business', code: 'core', label: 'Core', label_zh: '核心', color: '#0284c7', is_active: 1 }] }));
      }
      if (url === '/api/tags/devices/batch') {
        return Promise.resolve(response({ detail: 'Tag batch rejected' }, false, 403));
      }
      return Promise.resolve(response({}));
    });
    render(<MemoryRouter><InventoryDevicesTab {...props} /></MemoryRouter>);
    await screen.findByText('sw-1');
    useInventoryStore.setState({ selectedDeviceIds: ['dev-1'] });
    fireEvent.click(await screen.findByRole('button', { name: '批量标签' }));
    const popover = (await screen.findByText('为选中的 1 台设备添加标签')).closest('div.absolute') as HTMLElement;
    fireEvent.click(within(popover).getByRole('button', { name: '标签' }));
    const tagOption = await within(popover).findByText('核心');
    fireEvent.click(tagOption);
    fireEvent.click(within(popover).getByRole('button', { name: '应用标签' }));
    expect((await screen.findByRole('alert')).textContent).toContain('Tag batch rejected');
  });
});

