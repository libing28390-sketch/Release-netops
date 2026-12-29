import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import IPAddressTab from './IPAddressTab';
import { jsonResponse, parseJsonBody, stubFetchRoutes } from '../../test/http';

const prefixes = [
  { id: 'prefix-1', prefix: '10.0.0.0/24', name: 'Office', network_type: 'server', gateway: '10.0.0.1' },
  { id: 'prefix-2', prefix: '10.1.0.0/24', name: 'Remote', network_type: 'server', gateway: '10.1.0.1' },
];
const eligiblePool = (id: string, prefixId: string, start: string, end: string, extra: Record<string, unknown> = {}) => ({
  id, name: `Static ${id}`, prefix_id: prefixId, prefix: prefixes.find((p) => p.id === prefixId)?.prefix,
  start_ip: start, end_ip: end, status: 'active', management_mode: 'local_static',
  allocation_allowed: true, mark_populated: false, mark_utilized: false, policy_pending: false, ...extra,
});
const inventoryPayload = { items: [], total: 0, has_more: false, sites: [], summary: { gateways: 0, prefixes: 2, manual: 0, interface_observed: 0, discovered: 0 } };

const setup = (options: { suggestion?: Promise<Response>; poolRows?: Record<string, unknown>[]; poolStatus?: number; poolsByPrefix?: Record<string, Record<string, unknown>[]>; addressRows?: Record<string, unknown>[]; allPrefixes?: boolean } = {}) => {
  const requests: Array<{ url: string; method: string; body?: Record<string, unknown>; headers?: HeadersInit }> = [];
  const fetchMock = stubFetchRoutes((url, init, parsed) => {
    const method = String(init?.method || 'GET').toUpperCase();
    if (parsed.pathname === '/api/ipam/subnets') return jsonResponse(prefixes);
    if (parsed.pathname.endsWith('/matrix-availability')) return jsonResponse({ subnet_id: 'prefix-1', available: ['10.0.0.2'] });
    if (url.startsWith('/api/ipam/addresses?')) {
      const items = options.addressRows || [];
      return jsonResponse(parsed.searchParams.get('registered_only') === 'true' ? { items, total: items.length } : { ...inventoryPayload, items, total: items.length });
    }
    if (url.startsWith('/api/ipam/pools?')) {
      if (options.poolStatus && options.poolStatus !== 200) return jsonResponse({ detail: 'pool access denied' }, options.poolStatus);
      const rows = options.poolsByPrefix?.[parsed.searchParams.get('prefix_id') || ''] || options.poolRows || [];
      const start = (Number(parsed.searchParams.get('page')) - 1) * 100;
      return jsonResponse({ items: rows.slice(start, start + 100), total: rows.length });
    }
    if (parsed.pathname.startsWith('/api/ipam/subnets/') && parsed.pathname.endsWith('/next-available-ip')) {
      requests.push({ url, method });
      if (options.suggestion) return options.suggestion;
      return jsonResponse({ next_available_ip: '10.0.0.20', pending_discovery_count: 2 });
    }
    if (url.endsWith('/addresses') && method === 'POST') {
      requests.push({ url, method, body: parseJsonBody(init), headers: init?.headers });
      return jsonResponse({ id: 'ip-new', address: '10.0.0.20', status: 'active' });
    }
    if ((parsed.pathname === '/api/ipam/addresses/ip-1' && method === 'PUT') || (parsed.pathname === '/api/ipam/addresses/ip-1/release' && method === 'POST')) {
      requests.push({ url, method, body: parseJsonBody(init), headers: init?.headers });
      return jsonResponse(method === 'PUT' ? { id: 'ip-1' } : { ok: true });
    }
    return jsonResponse([]);
  });
  render(<MemoryRouter initialEntries={[options.allPrefixes ? '/ipam/ips' : '/ipam/ips?prefix_id=prefix-1']}><IPAddressTab language="zh" t={(key) => key} /></MemoryRouter>);
  return { fetchMock, requests };
};
const openAllocationForm = async () => {
  await screen.findByPlaceholderText('搜索 CIDR 或名称...');
  const allocate = screen.getByRole('button', { name: '分配IP地址' }) as HTMLButtonElement;
  await waitFor(() => expect(allocate.disabled).toBe(false));
  fireEvent.click(allocate);
  await screen.findByRole('heading', { name: '分配IP地址' });
};
const waitPoolSelect = async () => {
  const poolSelect = await screen.findByRole('combobox', { name: '分配范围' }) as HTMLSelectElement;
  await waitFor(() => expect(poolSelect.options).toHaveLength(2));
  await waitFor(() => expect(poolSelect.disabled).toBe(false));
  return poolSelect;
};

describe('IPAddressTab pool-bounded allocation', () => {
  beforeEach(() => { localStorage.removeItem('netops_token'); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('lists eligible static pools even if only page two contains one', async () => {
    const rows = Array.from({ length: 100 }, (_, i) => eligiblePool('off' + i, 'prefix-1', '10.0.0.1', '10.0.0.2', { allocation_allowed: false }));
    setup({ poolRows: [...rows, eligiblePool('last', 'prefix-1', '10.0.0.210', '10.0.0.220')] });
    await openAllocationForm();
    expect((await waitPoolSelect()).options[1].value).toBe('last');
  });
  it('keeps typed input when the outstanding suggestion arrives later', async () => {
    let resolve!: (res: Response) => void;
    const suggestion = new Promise<Response>(done => { resolve = done; });
    setup({ suggestion, poolRows: [eligiblePool('p', 'prefix-1', '10.0.0.10', '10.0.0.30')] });
    await openAllocationForm();
    await waitPoolSelect();
    fireEvent.click(screen.getByRole('button', { name: '获取推荐 IP' }));
    const field = screen.getByPlaceholderText('e.g. 10.1.1.10') as HTMLInputElement;
    fireEvent.change(field, { target: { value: '10.0.0.23' } });
    await act(async () => { resolve(jsonResponse({ next_available_ip: '10.0.0.20' })); await suggestion; });
    expect(field.value).toBe('10.0.0.23');
  });
  it('offers only pools that are active, local, allocatable, unpopulated, and confirmed', async () => {
    setup({
      poolRows: [
        eligiblePool('eligible', 'prefix-1', '10.0.0.10', '10.0.0.30'),
        eligiblePool('reserved', 'prefix-1', '10.0.0.40', '10.0.0.50', { status: 'reserved' }),
        eligiblePool('external', 'prefix-1', '10.0.0.60', '10.0.0.70', { management_mode: 'external_dhcp' }),
        eligiblePool('disabled', 'prefix-1', '10.0.0.80', '10.0.0.90', { allocation_allowed: false }),
        eligiblePool('populated', 'prefix-1', '10.0.0.100', '10.0.0.110', { mark_populated: true }),
        eligiblePool('pending', 'prefix-1', '10.0.0.120', '10.0.0.130', { policy_pending: true }),
      ],
    });
    await openAllocationForm();
    const poolSelect = await waitPoolSelect();
    expect(Array.from(poolSelect.options).map((o) => o.value)).toEqual(['', 'eligible']);
  });

  it('uses the selected pool for both the recommendation query and the create payload', async () => {
    const { requests } = setup({ poolRows: [eligiblePool('pool-1', 'prefix-1', '10.0.0.10', '10.0.0.30')] });
    await openAllocationForm();
    fireEvent.change(await waitPoolSelect(), { target: { value: 'pool-1' } });
    fireEvent.click(screen.getByRole('button', { name: '获取推荐 IP' }));
    await waitFor(() => expect(requests.some((r) => r.url === '/api/ipam/subnets/prefix-1/next-available-ip?pool_id=pool-1')).toBe(true));
    expect((screen.getByPlaceholderText('e.g. 10.1.1.10') as HTMLInputElement).value).toBe('10.0.0.20');
    expect(screen.getByText(/当前页面中另有 2 个/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '确定保存' }));
    await waitFor(() => expect(requests.some((r) => r.method === 'POST')).toBe(true));
    const post = requests.find((r) => r.method === 'POST')!;
    expect(post.body).toMatchObject({ subnet_id: 'prefix-1', pool_id: 'pool-1', address: '10.0.0.20' });
    expect(new Headers(post.headers).get('Idempotency-Key')).toBeTruthy();
  });

  it('clears the selected pool when the Prefix changes', async () => {
    setup({ poolsByPrefix: { 'prefix-1': [eligiblePool('pool-1', 'prefix-1', '10.0.0.10', '10.0.0.30')], 'prefix-2': [eligiblePool('pool-2', 'prefix-2', '10.1.0.10', '10.1.0.30')] } });
    await openAllocationForm();
    const poolSelect = await waitPoolSelect();
    fireEvent.change(poolSelect, { target: { value: 'pool-1' } });
    fireEvent.focus(screen.getByPlaceholderText('搜索 CIDR 或名称...'));
    fireEvent.click(await screen.findByRole('button', { name: /10\.1\.0\.0\/24/ }));
    await waitFor(() => expect(poolSelect.value).toBe(''));
    await waitFor(() => expect(poolSelect.options[1]?.value).toBe('pool-2'));
  });

  it('disables pool selection and reports 401/403 instead of assuming a pool is available', async () => {
    setup({ poolStatus: 403 });
    await openAllocationForm();
    const poolSelect = await screen.findByRole('combobox', { name: '分配范围' }) as HTMLSelectElement;
    expect((await screen.findByRole('alert')).textContent).toContain('当前账号没有查看此网段地址池的权限，已停止池选择。');
    expect(poolSelect.disabled).toBe(true);
    expect(Array.from(poolSelect.options).map((o) => o.value)).toEqual(['']);
  });

  it('keeps matrix mode when opening the first prefix from the address space', async () => {
    setup({ allPrefixes: true });
    const matrix = await screen.findByRole('button', { name: '矩阵' });
    await waitFor(() => expect((matrix as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(matrix);
    expect(await screen.findByTitle('10.0.0.2 (空闲)')).toBeTruthy();
  });

  it('keeps quick matrix allocation outside the pool selector', async () => {
    const { fetchMock, requests } = setup({ poolRows: [eligiblePool('pool-1', 'prefix-1', '10.0.0.10', '10.0.0.30')] });
    fireEvent.click(await screen.findByRole('button', { name: '矩阵' }));
    expect(await screen.findByTitle('10.0.0.3 (不可分配)')).toBeTruthy();
    expect(screen.queryByTitle('10.0.0.3 (空闲)')).toBeNull();
    fireEvent.click(await screen.findByTitle('10.0.0.2 (空闲)'));
    await screen.findByRole('heading', { name: '快速分配 IP' });
    expect(screen.queryByRole('combobox', { name: '分配范围' })).toBeNull();
    expect(fetchMock.mock.calls.some(([url]) => String(url).startsWith('/api/ipam/pools?'))).toBe(false);
    fireEvent.click(screen.getByRole('button', { name: '确认分配' }));
    await waitFor(() => expect(requests.some((r) => r.method === 'POST')).toBe(true));
    const post = requests.find((r) => r.method === 'POST')!;
    expect(post.body).not.toHaveProperty('pool_id');
    expect(new Headers(post.headers).get('Idempotency-Key')).toBeTruthy();
  });

  it('sends revisions for registered IP edits and release operations', async () => {
    const { requests } = setup({
      addressRows: [{
        id: 'ip-1', revision: 41, subnet_id: 'prefix-1', address: '10.0.0.30', hostname: 'server-1',
        device_id: '', interface_name: '', mac_address: '', device_type: 'server', purpose: 'business',
        status: 'active', description: '', expires_at: '', last_seen: '', created_at: '', updated_at: '',
        is_discovered: false, is_virtual_gateway: false, is_prefix_gateway: false,
      }],
    });
    fireEvent.click(within((await screen.findByText('10.0.0.30')).closest('tr')!).getByRole('button', { name: '编辑' }));
    await screen.findByRole('heading', { name: '编辑IP记录' });
    fireEvent.click(screen.getByRole('button', { name: '确定保存' }));
    await waitFor(() => expect(requests.some((r) => r.method === 'PUT')).toBe(true));
    expect(requests.find((r) => r.method === 'PUT')?.body).toMatchObject({ expected_revision: 41 });
    fireEvent.click(within(screen.getByText('10.0.0.30').closest('tr')!).getByRole('button', { name: '删除' }));
    fireEvent.click(await screen.findByRole('button', { name: '释放IP' }));
    await waitFor(() => expect(requests.some((r) => r.url.endsWith('/release'))).toBe(true));
    expect(requests.find((r) => r.url.endsWith('/release'))?.body).toEqual({ expected_revision: 41 });
  });
});
