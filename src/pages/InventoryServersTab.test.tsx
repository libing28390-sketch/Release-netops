import React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import InventoryServersTab from './InventoryServersTab';

vi.mock('../components/DataTable', () => ({ DataTable: ({ children }: { children: React.ReactNode }) => <table>{children}</table> }));
vi.mock('../components/PageHero', () => ({ default: ({ title }: { title: string }) => <h1>{title}</h1> }));

const response = (payload: unknown, ok = true, status = 200) => ({
  ok,
  status,
  json: vi.fn().mockResolvedValue(payload),
}) as unknown as Response;

const allServerColumns = ['主机名', '管理 IP', '设备角色', '厂商', '型号', '站点', '机柜', 'U 位', '状态', 'Ping', 'SSH', '部门'];

const renderServerPage = (extraProps: Partial<React.ComponentProps<typeof InventoryServersTab>> = {}) =>
  render(<InventoryServersTab language="zh" t={key => key} {...extraProps} />);

describe('InventoryServersTab column defaults and fixes', () => {
  beforeEach(() => {
    window.localStorage.removeItem('netops:inventory-servers:columns:v1');
    vi.stubGlobal('fetch', vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/api/cmdb/sites') {
        return Promise.resolve(response({ success: true, data: [{ id: 'site-1', site_name: '北京机房' }] }));
      }
      return Promise.resolve(response({ items: [], total: 0 }));
    }));
  });
  afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); });

  it('checks every available server column by default and restores all columns', async () => {
    renderServerPage();
    await screen.findByText('没有匹配的服务器');
    fireEvent.click(screen.getByRole('button', { name: '列设置' }));
    for (const column of allServerColumns) {
      expect((screen.getByRole('checkbox', { name: column }) as HTMLInputElement).checked).toBe(true);
    }
    fireEvent.click(screen.getByRole('checkbox', { name: 'Ping' }));
    expect((screen.getByRole('checkbox', { name: 'Ping' }) as HTMLInputElement).checked).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: '恢复默认列' }));
    expect((screen.getByRole('checkbox', { name: 'Ping' }) as HTMLInputElement).checked).toBe(true);
  });

  it('migrates the previously auto-saved server defaults to all columns', async () => {
    window.localStorage.setItem('netops:inventory-servers:columns:v1', JSON.stringify({
      hostname: true,
      management_ip: true,
      device_role: false,
      vendor: false,
      model: false,
      datacenter: false,
      rack: false,
      rack_unit: false,
      status: true,
      ping: false,
      ssh: false,
      department: false,
    }));
    renderServerPage();
    await screen.findByText('没有匹配的服务器');
    fireEvent.click(screen.getByRole('button', { name: '列设置' }));
    for (const column of allServerColumns) {
      expect((screen.getByRole('checkbox', { name: column }) as HTMLInputElement).checked).toBe(true);
    }
  });

  it('populates sites from /api/cmdb/sites, sends site_id instead of datacenter, and resets page on pageSize change', async () => {
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/api/cmdb/sites') {
        return Promise.resolve(response({ success: true, data: [{ id: 'site-bj', site_name: '北京机房' }] }));
      }
      return Promise.resolve(response({
        items: [{ id: 'srv-1', hostname: 'web-01', management_ip: '10.0.0.1', site_id: 'site-bj', site_name: '北京机房', status: 'active' }],
        total: 25,
      }));
    });
    vi.stubGlobal('fetch', fetchMock);
    renderServerPage();
    await screen.findByText('web-01');
    const siteSelect = await screen.findByTitle('按站点筛选');
    fireEvent.change(siteSelect, { target: { value: 'site-bj' } });
    await waitFor(() => {
      const req = fetchMock.mock.calls.find(([u]) => String(u).includes('site_id=site-bj'));
      expect(req).toBeTruthy();
      expect(String(req?.[0])).not.toContain('datacenter=');
    });
    fireEvent.click(screen.getByTitle('下一页'));
    await waitFor(() => {
      expect(fetchMock.mock.calls.some(([u]) => String(u).includes('page=2'))).toBe(true);
    });
    fireEvent.change(screen.getByRole('combobox', { name: /每页/ }), { target: { value: '20' } });
    await waitFor(() => {
      const lastAssetCall = [...fetchMock.mock.calls].reverse().find(([u]) => String(u).startsWith('/api/assets?'));
      const parsed = new URL(String(lastAssetCall?.[0]), window.location.origin);
      expect(parsed.searchParams.get('page')).toBe('1');
      expect(parsed.searchParams.get('page_size')).toBe('20');
    });
  });

  it('surfaces HTTP errors and hides write actions for Viewer', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation((input: RequestInfo | URL) => {
      const url = String(input);
      if (url === '/api/cmdb/sites') return Promise.resolve(response({ success: true, data: [] }));
      return Promise.resolve(response({ detail: 'Forbidden assets' }, false, 403));
    }));
    renderServerPage({ currentUserRole: 'Viewer' });
    expect((await screen.findByRole('alert')).textContent).toContain('Forbidden assets');
    expect(screen.queryByRole('button', { name: '测试连接' })).toBeNull();
    expect(screen.queryByRole('button', { name: '配置连接' })).toBeNull();
  });

  it('debounces search input by 250ms', async () => {
    vi.useFakeTimers();
    const fetchMock = vi.fn().mockImplementation((input: RequestInfo | URL) => {
      if (String(input) === '/api/cmdb/sites') return Promise.resolve(response({ success: true, data: [] }));
      return Promise.resolve(response({ items: [], total: 0 }));
    });
    vi.stubGlobal('fetch', fetchMock);
    renderServerPage();
    await act(async () => { await Promise.resolve(); });
    const initialAssetCalls = fetchMock.mock.calls.filter(([u]) => String(u).startsWith('/api/assets?')).length;
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索 IP、主机名或序列号' }), { target: { value: 'web-9' } });
    expect(fetchMock.mock.calls.filter(([u]) => String(u).startsWith('/api/assets?')).length).toBe(initialAssetCalls);
    await act(async () => { vi.advanceTimersByTime(250); await Promise.resolve(); });
    const calls = fetchMock.mock.calls.filter(([u]) => String(u).startsWith('/api/assets?'));
    expect(calls.length).toBe(initialAssetCalls + 1);
    expect(new URL(String(calls[calls.length - 1][0]), window.location.origin).searchParams.get('q')).toBe('web-9');
  });
});
