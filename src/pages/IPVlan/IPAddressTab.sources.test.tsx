import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import IPAddressTab from './IPAddressTab';

const response = (payload: unknown) => ({ ok: true, status: 200, json: async () => payload }) as Response;
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('preserves URL-based collected-source scope without an include-sources control', async () => {
  const formal = { id: 'ip-1', address: '192.0.2.10', hostname: 'registered-server', source: 'manual', status: 'active', site_id: 'hq', site_name: 'HQ', device_type: 'server' };
  const observed = { ...formal, id: 'discovered-arp-1', source: 'discovered', is_discovered: true, hostname: 'collected-host', device_type: 'host', observed_source_device_name: 'core-a', observed_source_type: 'arp', observed_context_key: 'VRF_BLUE', address_space_id: 'blue' };
  const fetcher = vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname === '/api/ipam/addresses') {
      const items = url.searchParams.get('registered_only') === 'true' ? [formal] : [formal, observed];
      return response({ items, total: items.length, summary: { manual: 1, discovered: items.length - 1 }, sites: [] });
    }
    return response([]);
  });
  vi.stubGlobal('fetch', fetcher);
  render(<MemoryRouter initialEntries={['/ipam/ips?view=sources']}><IPAddressTab language="zh" t={key => key} /></MemoryRouter>);
  expect(await screen.findByText('registered-server')).toBeTruthy();
  expect(await screen.findByText('collected-host')).toBeTruthy();
  expect(screen.queryByRole('checkbox', { name: '包含采集来源' })).toBeNull();
  fireEvent.click(screen.getByText('查看来源依据'));
  expect(screen.getByText('core-a')).toBeTruthy();
  expect(screen.getByText('VRF_BLUE')).toBeTruthy();
});


it('shows asset matches inline and keeps optional columns hidden by default', async () => {
  const items = [
    { id: 'manual-1', address: '192.0.2.1', status: 'active', asset_match: 'management_ip', asset_hostname: 'edge-1' },
    { id: 'manual-2', address: '192.0.2.2', status: 'active', asset_match: 'ambiguous' },
  ];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) =>
    String(input).includes('/addresses?') ? response({ items, total: items.length }) : response([])));
  render(<MemoryRouter initialEntries={['/ipam/ips']}><IPAddressTab language="zh" t={key => key} /></MemoryRouter>);
  expect(await screen.findByText('edge-1')).toBeTruthy();
  expect(screen.getByText('自动关联')).toBeTruthy();
  expect(screen.getByText('资产待确认')).toBeTruthy();
  expect(screen.queryByText('VLAN / 用途')).toBeNull();
  expect(screen.queryByText('备注')).toBeNull();
});


it.each(['', '&view=all'])('shows collected terminals and read-only candidates for prefix links %s', async suffix => {
  const queries: URLSearchParams[] = [];
  vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname !== '/api/ipam/addresses') return response([]);
    queries.push(url.searchParams);
    const items = url.searchParams.get('registered_only') === 'true' ? [] : [
      { id: 'a', address: '10.254.100.2', source: 'discovered', is_discovered: true, subnet_id: 'office', status: 'active' },
      { id: 'b', address: '10.254.100.3', source: 'discovered', is_discovered: true, prefix_candidate: true, status: 'scope_pending' },
    ];
    return response({ items, total: items.length, summary: { pending_candidates: items.length ? 1 : 0 } });
  }));
  render(<MemoryRouter initialEntries={[`/ipam/ips?prefix_id=office${suffix}`]}><IPAddressTab language="zh" t={key => key} /></MemoryRouter>);
  expect(await screen.findByText('10.254.100.2')).toBeTruthy();
  expect(queries[0].get('prefix_id')).toBe('office');
  expect(queries[0].get('registered_only')).toBe('false');
  expect(queries[0].get('include_pending')).toBe('true');
  expect(screen.getByText('10.254.100.3')).toBeTruthy();
  expect(screen.getByText('核对映射')).toBeTruthy();
  expect(screen.getAllByText('一键登记')).toHaveLength(1);
  fireEvent.click(screen.getByRole('button', { name: '仅已登记' }));
  expect(await screen.findByText('当前筛选范围暂无已登记的 IP 记录')).toBeTruthy();
  expect(queries.at(-1)?.has('include_pending')).toBe(false);
});

it('clears observed rows when switching to registered-only fails', async () => {
  vi.stubGlobal('fetch', async (input: RequestInfo | URL) => {
    const url = new URL(String(input), 'http://localhost');
    if (url.pathname !== '/api/ipam/addresses') return response([]);
    if (url.searchParams.get('registered_only') === 'true') return new Response(null, { status: 503 });
    const observed = { id: 'discovered-1', source: 'discovered', is_discovered: true, address: '192.0.2.11', hostname: 'observed-only', status: 'active', device_type: 'host' };
    return response({ total: 1, sites: [], items: [observed] });
  });
  render(<MemoryRouter initialEntries={['/ipam/ips?view=sources']}><IPAddressTab language="zh" t={key => key} /></MemoryRouter>);
  await screen.findByText('observed-only');
  fireEvent.click(screen.getByText('仅已登记'));
  await screen.findByText(/加载 IP 地址库存失败/);
  expect(screen.queryByText('observed-only')).toBeNull();
});
