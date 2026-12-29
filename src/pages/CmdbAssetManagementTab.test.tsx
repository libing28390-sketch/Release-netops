import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import CmdbAssetManagementTab from './CmdbAssetManagementTab';
import { jsonResponse, stubFetchRoutes } from '../test/http';

const ok = (data: unknown = []) => jsonResponse({ success: true, data });

describe('Unified CmdbAssetManagementTab', () => {
  beforeEach(() => {
    localStorage.removeItem('cmdb-asset-catalog-columns-v3');
    localStorage.setItem('netops_token', 'test-token');
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    localStorage.removeItem('netops_token');
    localStorage.removeItem('cmdb-asset-catalog-columns-v3');
  });

  it('keeps unlinked assets with extra columns and clears failed results on retry', async () => {
    localStorage.setItem('cmdb-asset-catalog-columns-v3', JSON.stringify({ platform: true, link_count: true }));
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname !== '/api/cmdb/assets') return ok([]);
      const status = parsed.searchParams.get('status');
      if (status === 'offline') return new Response(JSON.stringify({ detail: 'list unavailable' }), { status: 503 });
      const hostname = status === 'pending' ? 'after-retry' : 'unlinked';
      return ok({ total: 1, items: [{ id: 'asset', hostname, online_status: 'pending', asset_type: 'network_device' }] });
    });
    render(<MemoryRouter><CmdbAssetManagementTab language="zh" currentUser={{ role: 'Administrator' }} /></MemoryRouter>);
    await screen.findByText('unlinked');
    const filter = screen.getByText('全部状态').parentElement!;
    fireEvent.change(filter, { target: { value: 'offline' } });
    await screen.findByText('list unavailable');
    expect(screen.queryByText('unlinked')).toBeNull();
    fireEvent.change(filter, { target: { value: 'pending' } });
    await screen.findByText('after-retry');
    expect(screen.queryByText('list unavailable')).toBeNull();
  });

  it('renders 7 core columns without subtitle and deduplicates status/vendor/platform tags', async () => {
    const requestedUrls: URL[] = [];
    stubFetchRoutes((_url, _init, parsed) => {
      requestedUrls.push(parsed);
      if (parsed.pathname === '/api/cmdb/assets/tree') {
        return ok({ items: [{ site_id: 's1', site_name: '北京机房', asset_type: 'network_device', device_category: 'switch', device_role: 'core', online_status: 'offline', asset_count: 1 }] });
      }
      if (parsed.pathname === '/api/cmdb/assets') {
        return ok({
          total: 1,
          items: [{
            id: 'a1', device_id: 'd1', hostname: 'BJ-CORE-01', management_ip: '10.0.0.1',
            asset_tag: 'AT-01', serial_number: 'SN-01', asset_type: 'network_device',
            device_category: 'switch', device_role: 'core', vendor: 'Huawei', model: 'S7706',
            platform: 'VRPv8', site_id: 's1', site_name: '北京机房', online_status: 'offline',
            lifecycle_status: 'production',
            tags: [
              { id: 't1', label: 'offline', label_zh: '离线', color: '#e11d48', category: 'status' },
              { id: 't2', label: 'Huawei', label_zh: 'Huawei', color: '#2563eb', category: 'vendor' },
              { id: 't3', label: 'core', label_zh: '核心骨干', color: '#0284c7', category: 'business' },
              { id: 't4', label: 'ha', label_zh: '高可用HA', color: '#059669', category: 'business' },
              { id: 't5', label: 'prod', label_zh: '生产', color: '#7c3aed', category: 'business' },
            ],
          }],
        });
      }
      return ok([]);
    });

    render(
      <MemoryRouter initialEntries={['/cmdb/assets']}>
        <CmdbAssetManagementTab language="zh" currentUser={{ role: 'Administrator' }} />
      </MemoryRouter>,
    );

    expect(await screen.findByRole('heading', { name: '资产与设备' })).toBeTruthy();
    expect(screen.queryByText(/按站点、资产类型、设备类别/)).toBeNull();
    const row = within(await screen.findByRole('row', { name: /BJ-CORE-01/ }));
    expect(row.getByText('核心骨干')).toBeTruthy();
    expect(row.getByText('高可用HA')).toBeTruthy();
    expect(row.getByText('+1')).toBeTruthy();
    expect(row.queryByText('Huawei')).toBeNull();
    expect(row.getAllByText('离线')).toHaveLength(1);
    expect(row.getByRole('button', { name: '采集接口' })).toBeTruthy();
    expect(requestedUrls.some((u) => u.pathname === '/api/cmdb/assets')).toBe(true);
  });

  it('auto-opens advanced filters and switches to /api/cmdb/resources for ?advanced=1 and ?view=devices', async () => {
    const resourceUrls: URL[] = [];
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/cmdb/resources') {
        resourceUrls.push(parsed);
        return ok({ total: 0, items: [] });
      }
      if (parsed.pathname === '/api/tags/definitions') return ok([]);
      return ok({ items: [], total: 0 });
    });

    render(
      <MemoryRouter initialEntries={['/cmdb/assets?view=devices&advanced=1']}>
        <CmdbAssetManagementTab language="zh" currentUser={{ role: 'Viewer' }} />
      </MemoryRouter>,
    );

    await waitFor(() => expect(resourceUrls.length).toBeGreaterThan(0));
    expect(resourceUrls[0].searchParams.get('asset_type')).toBe('network_device');
    expect(screen.getByRole('button', { name: '精确' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '精确' }));
    await waitFor(() => expect(resourceUrls.some((u) => u.searchParams.get('search_mode') === 'exact')).toBe(true));
  });

  it('forwards unassigned site/role sentinels, hides Collect interfaces for Viewer, and preserves asset_type on reset', async () => {
    const resourceUrls: URL[] = [];
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/cmdb/assets/tree') {
        return ok({
          items: [{ site_id: 'unassigned', site_name: 'Unassigned site', asset_type: 'network_device', device_category: 'switch', device_role: 'unassigned', online_status: 'online', asset_count: 1 }],
        });
      }
      if (parsed.pathname === '/api/cmdb/resources') {
        resourceUrls.push(parsed);
        return ok({
          total: 1,
          items: [{
            id: 'a1', device_id: 'd1', hostname: 'SW-UNASSIGNED', management_ip: '10.0.0.9',
            asset_tag: 'AT-9', serial_number: 'SN-9', asset_type: 'network_device',
            device_category: 'switch', device_role: '', vendor: 'Cisco', model: 'C9300',
            online_status: 'online', lifecycle_status: 'production',
          }],
        });
      }
      if (parsed.pathname === '/api/tags/definitions') return ok([]);
      return ok({ items: [], total: 0 });
    });

    render(
      <MemoryRouter initialEntries={['/cmdb/assets?view=devices&advanced=1']}>
        <CmdbAssetManagementTab language="zh" currentUser={{ role: 'Viewer' }} />
      </MemoryRouter>,
    );

    const row = within(await screen.findByRole('row', { name: /SW-UNASSIGNED/ }));
    expect(row.queryByRole('button', { name: '采集接口' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Unassigned site/ }));
    await waitFor(() => expect(resourceUrls.some((u) => u.searchParams.get('site_id') === 'unassigned')).toBe(true));
    fireEvent.click(screen.getByRole('button', { name: '重置条件' }));
    await waitFor(() => {
      const last = resourceUrls[resourceUrls.length - 1];
      expect(last.searchParams.get('asset_type')).toBe('network_device');
      expect(last.searchParams.get('site_id')).toBeNull();
    });
  });

  it('renders mobile card list without a wide table on <768px viewports', async () => {
    vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
      matches: query.includes('max-width: 767px'),
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })));
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/cmdb/assets/tree') return ok({ items: [] });
      if (parsed.pathname === '/api/cmdb/assets') {
        return ok({
          total: 1,
          items: [{
            id: 'a-mob', device_id: 'd-mob', hostname: 'MOBILE-SW-01', management_ip: '10.1.1.1',
            asset_tag: 'AT-M1', serial_number: 'SN-M1', asset_type: 'network_device',
            device_category: 'switch', device_role: 'access', vendor: 'Cisco', model: 'C9200',
            site_name: '上海机房', online_status: 'online', lifecycle_status: 'production',
          }],
        });
      }
      return ok([]);
    });

    render(
      <MemoryRouter initialEntries={['/cmdb/assets']}>
        <CmdbAssetManagementTab language="zh" currentUser={{ role: 'Administrator' }} />
      </MemoryRouter>,
    );

    expect(await screen.findByText('MOBILE-SW-01')).toBeTruthy();
    expect(document.querySelector('table')).toBeNull();
    expect(screen.getByText('10.1.1.1')).toBeTruthy();
    expect(screen.getByText('上海机房')).toBeTruthy();
    expect(screen.getByRole('button', { name: '采集接口' })).toBeTruthy();
  });
});
