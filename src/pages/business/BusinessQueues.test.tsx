import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import WorkbenchPage from './WorkbenchPage';
import RequestListPage from './RequestListPage';

const row = {
  id: 'r1', request_number: 'RC-01', title: '测试园区扩容', business_kind: 'resource_check',
  workflow_state: 'network_check', status: 'in_progress', row_version: 1, requester_username: 'alice',
  customer_name: '测试客户', current_step: 'network_check', current_step_state: 'ready',
  current_group_name: '网络资源组', check_state: 'not_approved',
};
const page = { items: [row], total: 1, page: 1, page_size: 10 };
const reply = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' }, }));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it('opens the first queued request without claiming it, and distinguishes missing service data from zero', async () => {
  const navigate = vi.fn();
  const fetcher = vi.fn((url: string, _init?: RequestInit) => {
    if (url.includes('/workbench/summary')) return reply({ pending_for_me: 1, open_checks: 1, open_activations: 0, my_services: 2, abnormal_services: null, });
    if (url.endsWith('/requests/r1')) return reply({ ...row, details: {}, steps: [], timeline: [], reservations: [], allowed_actions: [], required_fields: [], });
    return reply(url.includes('scope=todo') ? page : { ...page, items: [], total: 0 });
  });
  vi.stubGlobal('fetch', fetcher);
  render(<WorkbenchPage language="zh" onNavigate={navigate} />);
  const overview = await screen.findByRole('region', { name: '业务概况' });
  expect(within(overview).getByText('异常线路').parentElement?.textContent).toContain('—');
  fireEvent.click(within(overview).getByRole('button', { name: /核查进行中/ }));
  expect(navigate).toHaveBeenCalledWith('checks');
  const pending = screen.getByRole('region', { name: '待我处理' });
  fireEvent.click(await within(pending).findByRole('button', { name: /RC-01/ }));
  const dialog = await screen.findByRole('dialog');
  await waitFor(() => expect(dialog.textContent).toContain('测试园区扩容'));
  expect(fetcher.mock.calls.some(([url]) => url.endsWith('/requests/r1'))).toBe(true);
  expect(fetcher.mock.calls.some(([, init]) => init?.method === 'POST')).toBe(false);
});

it('shows a failed summary with a local retry instead of substituting zero counts', async () => {
  const fetcher = vi.fn((url: string) => url.includes('/workbench/summary') ? reply({}, 503) : reply({ ...page, items: [], total: 0 }));
  vi.stubGlobal('fetch', fetcher);
  render(<WorkbenchPage language="en" />);
  expect(await screen.findByRole('alert')).toBeTruthy();
  expect(screen.queryByRole('region', { name: 'Summary' })).toBeNull();
  fetcher.mockResolvedValueOnce(await reply({ pending_for_me: 0, open_checks: 0, open_activations: 0, my_services: null, abnormal_services: null, }));
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByRole('region', { name: 'Summary' })).toBeTruthy();
  expect(fetcher.mock.calls.filter(([url]) => url.includes('/requests'))).toHaveLength(2);
});

it('does not show empty results on access failure; searches and resets within the same scope', async () => {
  const fetcher = vi.fn((url: string) => reply(url.includes('search=missing') ? { ...page, items: [], total: 0 } : page));
  fetcher.mockResolvedValueOnce(await reply({}, 403));
  vi.stubGlobal('fetch', fetcher);
  render(<RequestListPage language="en" kind="resource_check" />);
  expect(await screen.findByText('Access denied')).toBeTruthy();
  expect(screen.queryByText(/0 total|0 items|Nothing waiting/)).toBeNull();
  expect(screen.queryByRole('button', { name: 'New check' })).toBeNull();
  fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
  expect(await screen.findByText(row.title)).toBeTruthy();
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'missing' } });
  fireEvent.click(screen.getByRole('button', { name: 'Search' }));
  expect(await screen.findByText('No matching requests')).toBeTruthy();
  fireEvent.click(screen.getByRole('button', { name: 'Reset filters' }));
  expect(await screen.findByText(row.title)).toBeTruthy();
  const url = new URL(fetcher.mock.calls.at(-1)![0], 'https://example.invalid');
  expect(url.searchParams.get('scope')).toBe('todo');
  expect(url.searchParams.get('state')).toBe('open');
  expect(url.searchParams.has('search')).toBe(false);
});

it('switches directly to scope=mine without firing a wasted extra fetch for old scope on creation', async () => {
  const fetcher = vi.fn((url: string, init?: RequestInit) => {
    if (init?.method === 'POST' && url.includes('/resource-checks')) return reply({ id: 'rc-new', request_number: 'RC-NEW' });
    if (url.includes('/customers')) return reply({ items: [], total: 0, page: 1, page_size: 100 });
    if (url.endsWith('/requests/rc-new')) return reply({ ...row, id: 'rc-new', request_number: 'RC-NEW', details: {}, steps: [], timeline: [], reservations: [], allowed_actions: [], required_fields: [] });
    return reply({ ...page, items: [], total: 0 });
  });
  vi.stubGlobal('fetch', fetcher);
  render(<RequestListPage language="en" kind="resource_check" canCreate defaultScope="todo" />);
  await waitFor(() => expect(fetcher.mock.calls.filter(([u]) => String(u).includes('/api/business/requests?'))).toHaveLength(1));

  fireEvent.click(screen.getByRole('button', { name: 'New check' }));
  for (const [label, value] of [['Customer', 'Acme'], ['Expected date', '2026-12-28'], ['A end', 'Site A'], ['Z end', 'Site Z']]) {
    fireEvent.change(screen.getByLabelText(label + ' (required)'), { target: { value } });
  }
  fireEvent.click(screen.getByRole('button', { name: 'Submit' }));
  await waitFor(() => {
    const listCalls = fetcher.mock.calls.filter(([u]) => String(u).includes('/api/business/requests?'));
    expect(listCalls).toHaveLength(2);
    expect(new URL(String(listCalls[1][0]), 'https://example.invalid').searchParams.get('scope')).toBe('mine');
  });
});

