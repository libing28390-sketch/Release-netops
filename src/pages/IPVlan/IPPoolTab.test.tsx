import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import * as exportMenu from '../../components/ui/TableExportMenu';
import IPPoolTab from './IPPoolTab';
import { jsonResponse, parseJsonBody, stubFetchRoutes } from '../../test/http';

const prefix = { id: 'prefix-1', prefix: '10.0.0.0/24', name: 'Office', tenant_id: 'tenant-default' };
const basePool = {
  id: 'pool-1', revision: 7, name: 'Reserved range', prefix_id: 'prefix-1', prefix: '10.0.0.0/24',
  prefix_name: 'Office', start_ip: '10.0.0.100', end_ip: '10.0.0.109', description: '',
  status: 'reserved', tenant_id: 'tenant-default', tenant_name: null, total_ips: 10, used_ips: 0, utilization: 0,
};

const setup = (poolRows: Record<string, unknown>[] = [], subnets: unknown[] = [prefix], shouldRender = true) => {
  const fetchMock = stubFetchRoutes((url, init) => {
    if (url.startsWith('/api/ipam/pools?')) return jsonResponse({ items: poolRows, total: poolRows.length });
    if (url.startsWith('/api/ipam/subnets')) return jsonResponse(subnets);
    if (url === '/api/ipam/pools' && init?.method === 'POST') return jsonResponse({ id: 'pool-new' });
    if (url.startsWith('/api/ipam/pools/') && init?.method === 'PUT') return jsonResponse({ ok: true });
    return jsonResponse({});
  });
  if (shouldRender) render(<IPPoolTab language="zh" t={(key) => key} />);
  return fetchMock;
};
const openCreateForm = async () => {
  await screen.findByText('暂无地址范围记录');
  fireEvent.click(screen.getByRole('button', { name: '创建地址池' }));
  await screen.findByRole('heading', { name: '新建地址池' });
};
const fillRequiredFields = () => {
  for (const [label, value] of [['地址池名称 *', 'Office static'], ['所属网段 *', 'prefix-1'], ['起始 IP 地址 *', '10.0.0.100'], ['结束 IP 地址 *', '10.0.0.109']] as const) {
    fireEvent.change(screen.getByLabelText(label), { target: { value } });
  }
};
const findWriteCall = (fetchMock: ReturnType<typeof vi.fn>, url: string, method: 'POST' | 'PUT') =>
  fetchMock.mock.calls.find(([u, req]) => String(u) === url && req?.method === method)!;

describe('IPPoolTab status presentation', () => {
  beforeEach(() => {
    localStorage.removeItem('netops_token');
    setup([{ ...basePool, management_mode: 'reserved', allocation_allowed: false, mark_populated: false, mark_utilized: false, policy_pending: false }], [], false);
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

  it.each(['zh', 'en'])('exports the visible policy in order across scoped pool pages (%s)', async language => {
    const menu = vi.spyOn(exportMenu, 'TableExportMenu');
    const active = { ...basePool, status: 'active', management_mode: 'local_static', allocation_allowed: true, mark_utilized: true };
    const pending = { ...basePool, name: 'Pending range', policy_pending: true };
    const requests: URLSearchParams[] = [];
    stubFetchRoutes((url, _init, parsed) => {
      if (url.startsWith('/api/ipam/subnets')) return jsonResponse([prefix]);
      if (parsed.searchParams.get('page_size') === '100') requests.push(parsed.searchParams);
      return jsonResponse({ items: [parsed.searchParams.get('page') === '2' ? pending : active], total: 2 });
    });
    render(<IPPoolTab language={language} t={key => key} prefixId={prefix.id} embedded />);
    await screen.findByText(active.name);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: ' range ' } });
    await waitFor(() => expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).includes('q=range'))).toBe(true));
    const table = screen.getByRole('table') as HTMLTableElement;
    const visible = exportMenu.readVisibleTableData(table);
    const load = menu.mock.calls.at(-1)?.[0].exportData;
    if (typeof load !== 'function') throw new Error('Missing address pool export');
    const data = await load();
    expect(data.headers).toEqual(visible.headers);
    expect(data.rows).toHaveLength(2);
    expect(data.rows[0].map(String)).toEqual(visible.rows[0]);
    expect(data.rows[0][4]).toBe(language === 'zh' ? '本地静态 · 本地分配: 允许 · 单 IP 登记: 未禁止 · 计入整段利用率: 是' : 'Local static · Local allocation: Allowed · Single IP registration: Not blocked · Count full range: Yes');
    expect(data.rows[1][4]).toContain(language === 'zh' ? '策略未确认，分配受限' : 'Policy pending; allocations are restricted');
    expect(requests.map(p => [p.get('prefix_id'), p.get('q'), p.get('page')])).toEqual([[prefix.id, 'range', '1'], [prefix.id, 'range', '2']]);
    const header = table.tHead!.rows[0];
    header.cells[1].hidden = true;
    header.prepend(header.cells[4]);
    const reorder = <T,>(r: T[]) => [r[4], r[0], r[2], r[3], ...r.slice(5)];
    expect(await load()).toEqual({ headers: reorder(data.headers), rows: data.rows.map(reorder) });
  });

  it('uses a warning tone for reserved pools', async () => {
    render(<IPPoolTab language="zh" t={(key) => key} />);
    const badge = (await screen.findByText('RESERVED')).closest('span');
    expect(badge?.className).toContain('bg-amber-50');
    expect(badge?.className).not.toContain('bg-emerald-50');
  });

  it('shows legacy pools with an unknown policy as pending and allocation restricted', async () => {
    setup([{ ...basePool, management_mode: null, allocation_allowed: false, policy_pending: true }]);
    for (const label of ['策略待确认', '策略未确认，分配受限', '本地分配: 受限']) expect(await screen.findByText(label)).toBeTruthy();
  });

  it('shows a non-active local static pool as paused even when allocation is configured', async () => {
    const fetchMock = setup([{ ...basePool, management_mode: 'local_static', allocation_allowed: true, mark_populated: false, mark_utilized: false, policy_pending: false }]);
    expect(await screen.findByText('本地分配: 暂停')).toBeTruthy();
    expect(screen.getByText('生命周期状态为保留，当前暂停分配')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '编辑' }));
    const allocation = await screen.findByLabelText('允许本地静态分配') as HTMLInputElement;
    expect(allocation.checked).toBe(true);
    expect(screen.getByText(/管理方式和分配策略会保留/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText('生命周期状态'), { target: { value: 'active' } });
    expect(allocation.checked).toBe(true);
    expect(screen.queryByText(/管理方式和分配策略会保留/)).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '确认保存' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => String(url) === '/api/ipam/pools/pool-1' && init?.method === 'PUT')).toBe(true));
    expect(parseJsonBody(findWriteCall(fetchMock, '/api/ipam/pools/pool-1', 'PUT')[1])).toMatchObject({ status: 'active', management_mode: 'local_static', allocation_allowed: true, expected_revision: 7 });
  });

  it('requires an explicit management mode before creating a pool', async () => {
    const fetchMock = setup();
    await openCreateForm();
    fillRequiredFields();
    fireEvent.click(screen.getByRole('button', { name: '确认保存' }));
    expect(await screen.findByText('请选择地址池管理方式')).toBeTruthy();
    expect(fetchMock.mock.calls.some(([url, init]) => String(url) === '/api/ipam/pools' && init?.method === 'POST')).toBe(false);
  });

  it('keeps utilization independent from allocation and disables allocation for external pools', async () => {
    setup();
    await openCreateForm();
    const allocation = screen.getByLabelText('允许本地静态分配') as HTMLInputElement;
    const utilized = screen.getByLabelText('利用率按整个地址范围计入') as HTMLInputElement;
    fireEvent.change(screen.getByLabelText('管理方式 *'), { target: { value: 'local_static' } });
    fireEvent.click(utilized);
    expect(utilized.checked).toBe(true);
    expect(allocation.checked).toBe(false);
    fireEvent.click(allocation);
    expect(allocation.checked).toBe(true);
    fireEvent.change(screen.getByLabelText('管理方式 *'), { target: { value: 'external_dhcp' } });
    expect(allocation.checked).toBe(false);
    expect(allocation.disabled).toBe(true);
  });

  it('sends the independent policy fields when creating a local static pool', async () => {
    const fetchMock = setup();
    await openCreateForm();
    fillRequiredFields();
    fireEvent.change(screen.getByLabelText('管理方式 *'), { target: { value: 'local_static' } });
    for (const label of ['允许本地静态分配', '禁止在范围内创建单个 IP 地址', '利用率按整个地址范围计入']) fireEvent.click(screen.getByLabelText(label));
    fireEvent.click(screen.getByRole('button', { name: '确认保存' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => String(url) === '/api/ipam/pools' && init?.method === 'POST')).toBe(true));
    const [, init] = findWriteCall(fetchMock, '/api/ipam/pools', 'POST');
    const payload = parseJsonBody(init);
    expect(payload).toMatchObject({ management_mode: 'local_static', allocation_allowed: true, mark_populated: true, mark_utilized: true });
    expect(new Headers(init?.headers).get('Idempotency-Key')).toBeTruthy();
    expect(payload).not.toHaveProperty('tenant_id');
    expect(payload).not.toHaveProperty('address_space_id');
  });

  it('allows an operator to resolve and save policy for an older pending pool', async () => {
    const fetchMock = setup([{ ...basePool, management_mode: null, allocation_allowed: false, mark_populated: false, mark_utilized: false, policy_pending: true }]);
    expect(await screen.findByText('策略未确认，分配受限')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '编辑' }));
    fireEvent.change(await screen.findByLabelText('管理方式 *'), { target: { value: 'local_static' } });
    fireEvent.click(screen.getByLabelText('允许本地静态分配'));
    fireEvent.click(screen.getByLabelText('利用率按整个地址范围计入'));
    fireEvent.click(screen.getByRole('button', { name: '确认保存' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => String(url) === '/api/ipam/pools/pool-1' && init?.method === 'PUT')).toBe(true));
    expect(parseJsonBody(findWriteCall(fetchMock, '/api/ipam/pools/pool-1', 'PUT')[1])).toMatchObject({ management_mode: 'local_static', allocation_allowed: true, mark_populated: false, mark_utilized: true, expected_revision: 7 });
  });

  it('sends a stable idempotency key for a pool create retry', async () => {
    const seenKeys: string[] = [];
    let createAttempts = 0;
    stubFetchRoutes((url, init) => {
      if (url.startsWith('/api/ipam/pools?')) return jsonResponse({ items: [], total: 0 });
      if (url.startsWith('/api/ipam/subnets')) return jsonResponse([prefix]);
      if (url === '/api/ipam/pools' && init?.method === 'POST') {
        seenKeys.push(new Headers(init.headers).get('Idempotency-Key') || '');
        return (++createAttempts) === 1 ? jsonResponse({ detail: 'temporary failure' }, 503) : jsonResponse({ id: 'pool-new' });
      }
      return jsonResponse({});
    });
    render(<IPPoolTab language="zh" t={(key) => key} />);
    await openCreateForm();
    fillRequiredFields();
    fireEvent.change(screen.getByLabelText('管理方式 *'), { target: { value: 'local_static' } });
    fireEvent.click(screen.getByRole('button', { name: '确认保存' }));
    expect(await screen.findByText('temporary failure')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '确认保存' }));
    await waitFor(() => expect(seenKeys).toHaveLength(2));
    expect(seenKeys[0]).toBeTruthy();
    expect(seenKeys[1]).toBe(seenKeys[0]);
  });

  it('sends the row revision with pool deletion', async () => {
    const fetchMock = setup([{ ...basePool, management_mode: 'reserved', allocation_allowed: false }]);
    await screen.findByText('RESERVED');
    fireEvent.click(screen.getByRole('button', { name: '删除' }));
    fireEvent.click(await screen.findByRole('button', { name: '确定删除' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url, init]) => String(url).startsWith('/api/ipam/pools/pool-1?') && init?.method === 'DELETE')).toBe(true));
    const [url] = fetchMock.mock.calls.find(([requestUrl, init]) => String(requestUrl).startsWith('/api/ipam/pools/pool-1?') && init?.method === 'DELETE')!;
    expect(new URL(String(url), 'http://localhost').searchParams.get('expected_revision')).toBe('7');
  });
});
