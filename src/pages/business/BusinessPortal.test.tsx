import React from 'react';
import userEvent from '@testing-library/user-event';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { formatBandwidth, isBusinessProfile, monitoringStatusLabel, readBusinessSession } from '../../domain/businessProfile';
import BusinessPortal, { portalPageFromPath, summarizeQuality } from './BusinessPortal';
import MyServicesPage from './MyServicesPage';
import RequestListPage from './RequestListPage';
import WorkbenchPage from './WorkbenchPage';
import BusinessSettingsPage from './BusinessSettingsPage';
import { buildResult, missingFields, passFields } from './RequestDetailDialog';
import { EMPTY_CHECK_FORM, validateCheckForm } from './ResourceCheckDialog';
import type { BusinessRequestDetail } from './api';
import { jsonResponse, parseJsonBody, stubFetchRoutes } from '../../test/http';

const reply = (status: number, body: unknown) => jsonResponse(body, status);
const service = {
  id: 'svc-1', service_code: 'MPLS-001', name: '北京-武汉 MPLS', service_type: 'l3vpn', status: 'active',
  customer_name: '示例客户', contracted_down_bps: 1_000_000_000, contracted_up_bps: 500_000_000,
  monitoring_status: 'not_configured', endpoints: [{ endpoint_key: 'a', name: '北京站' }, { endpoint_key: 'z', name: '武汉站' }],
};
const row = {
  id: 'rc-1', request_number: 'RC-20261210-000001', title: '示例客户 资源核查', business_kind: 'resource_check',
  workflow_state: 'network_check', status: 'in_progress', row_version: 1, requester_username: 'wang',
  created_at: '2026-12-10T01:00:00Z', updated_at: '2026-12-10T01:00:00Z', customer_name: '示例客户',
  business_type: 'mpls_l3vpn', bandwidth_down_bps: 100_000_000, current_step: 'network_check',
  current_step_state: 'ready', current_group_name: '网络资源组', check_state: 'not_approved',
};
const detail = (over: Partial<BusinessRequestDetail> = {}): BusinessRequestDetail => ({
  id: 'rc-1', request_number: 'RC-20261210-000001', business_kind: 'resource_check', title: '示例客户 资源核查',
  status: 'in_progress', workflow_state: 'network_check', row_version: 3, requester_username: 'wang',
  details: { business_type: 'mpls_l3vpn', customer_name: '示例客户', endpoint_a: { name: '北京' }, endpoint_z: { name: '武汉' }, bandwidth_down_bps: 100_000_000, bandwidth_up_bps: 100_000_000, expected_activation_date: '2026-12-28' },
  steps: [{ id: 's1', step_key: 'network_check', ordinal: 1, action_kind: 'check', attempt: 1, state: 'ready', group_id: 'g1', group_name: '网络资源组', actor_name: '', assignee_name: '', result: {} }],
  current_step: 'network_check', current_group_name: '网络资源组', current_assignee_name: '',
  allowed_actions: ['claim', 'pass', 'return', 'reject'], required_fields: ['conclusion'],
  timeline: [{ id: 'e1', event_type: 'submitted', actor_username: 'wang', summary: '业务申请已提交', created_at: '2026-12-10T01:00:00Z', details: {} }],
  check_result: null, activation: null, can_start_activation: false, can_reserve: true, reservations: [], can_confirm_conditions: false, ...over,
});

describe('business helpers', () => {
  afterEach(() => { localStorage.clear(); sessionStorage.clear(); });
  it('recognises only the restricted business profiles', () => {
    expect(isBusinessProfile('Sales')).toBe(true);
    expect(isBusinessProfile('Business Staff')).toBe(true);
    expect(isBusinessProfile('Change Requester')).toBe(false);
  });
  it('opens the portal only with a token and a business snapshot', () => {
    sessionStorage.setItem('netops_session_snapshot', JSON.stringify({ username: 'wang', role_profile: 'Sales' }));
    expect(readBusinessSession()).toBeNull();
    localStorage.setItem('netops_token', 't');
    expect(readBusinessSession()?.username).toBe('wang');
  });
  it('never invents bandwidth or monitoring values', () => {
    expect(formatBandwidth(1_000_000_000)).toBe('1G');
    expect(formatBandwidth(null)).toBe('未填写');
    expect(monitoringStatusLabel('not_configured')).toBe('监控未配置');
  });
  it('summarises quality from valid samples only', () => {
    const point = (valid: boolean, rtt: number | null, loss: number | null) => ({ observed_at: '2026-12-10T06:00:00Z', path_scope: 'ce_pe', status: 'healthy', valid, rtt_ms: rtt, loss_percent: loss });
    expect(summarizeQuality([])).toEqual({ total: 0, valid: 0, coverage: null, avgRtt: null, maxLoss: null });
    expect(summarizeQuality([point(true, 10, 0), point(true, 20, 5), point(false, null, null)])).toEqual({ total: 3, valid: 2, coverage: 67, avgRtt: 15, maxLoss: 5 });
  });
  it('maps portal paths and keeps staff out of the sales-only page', () => {
    expect(portalPageFromPath('/business/resource-checks', false)).toBe('checks');
    expect(portalPageFromPath('/business/my-services', false)).toBe('services');
    expect(portalPageFromPath('/business/my-services', true)).toBe('workbench');
    expect(portalPageFromPath('/', false)).toBe('workbench');
  });
  it('builds step fields per business rule', () => {
    const d = detail();
    const check = passFields(d, d.steps[0], true);
    expect(check.map((s) => s.key)).toEqual(['conclusion']);
    expect(missingFields(check, {})).toEqual(['conclusion']);
    const leader = passFields(d, { ...d.steps[0], step_key: 'leader_approval', action_kind: 'approve' }, true);
    expect(leader.map((s) => s.key)).toEqual(expect.arrayContaining(['decision', 'conditions', 'valid_days']));
    expect(missingFields(leader, { decision: 'conditional' })).toContain('conditions');
    expect(buildResult(leader, { decision: 'conditional', conditions: '先扩容\n 再割接 ', valid_days: '15' })).toEqual({ decision: 'conditional', conditions: ['先扩容', '再割接'], valid_days: 15 });
    const act = detail({ business_kind: 'activation', change_orders: [], required_fields: [] });
    expect(passFields(act, { ...act.steps[0], step_key: 'network_config', action_kind: 'execute' }, true).map((s) => s.key)).toEqual(['no_device_change', 'manual_evidence']);
    expect(passFields({ ...act, change_orders: [{ id: 'c', order_number: 'BG1', title: '', status: 'completed' }] }, { ...act.steps[0], step_key: 'network_config', action_kind: 'execute' }, true)).toEqual([]);
    expect(passFields(act, { ...act.steps[0], step_key: 'acceptance', action_kind: 'accept' }, true)[0]).toMatchObject({ key: 'test_report_ref', required: true });
  });
  it('validates the resource check form', () => {
    expect(Object.keys(validateCheckForm(EMPTY_CHECK_FORM, true))).toEqual(expect.arrayContaining(['customer_name', 'a_name', 'z_name', 'date']));
    expect(validateCheckForm({ ...EMPTY_CHECK_FORM, business_type: 'internet', customer_name: 'x', a_name: 'a', date: '2026-12-28' }, true)).toEqual({});
  });
});

describe('stand-alone business portal navigation', () => {
  const initialUrl = window.location.href;
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => {
    fetchMock = stubFetchRoutes((url) => url.includes('/workbench/summary')
      ? reply(200, { pending_for_me: 0, open_checks: 1, open_activations: 0, my_services: null, abnormal_services: null })
      : reply(200, { items: [], total: 0, page: 1, page_size: 20 }));
  });
  afterEach(() => { cleanup(); window.history.replaceState(null, '', initialUrl); vi.unstubAllGlobals(); });

  it('keeps one set of sales links and keyboard focus across route changes', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, '', '/business/my-services');
    render(<BusinessPortal session={{ username: 'wang', role_profile: 'Sales' }} />);
    const nav = within(screen.getByRole('navigation', { name: '业务运营导航' }));
    expect(nav.getAllByRole('link').map((link) => link.getAttribute('href'))).toEqual(['/business/workbench', '/business/my-services', '/business/resource-checks', '/business/activations']);
    expect(nav.getByRole('link', { current: 'page' }).textContent).toBe('我的线路');
    const checks = nav.getByRole('link', { name: '资源核查' });
    checks.focus();
    await user.keyboard('{Enter}');
    expect(window.location.pathname).toBe('/business/resource-checks');
    expect(document.activeElement).toBe(checks);
    expect(nav.getByRole('link', { current: 'page' })).toBe(checks);
    expect(screen.getByRole('main', { name: '资源核查' })).toBeTruthy();
    expect(screen.getAllByRole('button', { name: '新建资源核查' }).length).toBeGreaterThan(0);
    window.history.replaceState(null, '', '/business/activations');
    fireEvent(window, new PopStateEvent('popstate'));
    expect(nav.getByRole('link', { current: 'page' }).textContent).toBe('开通实施');
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).includes('kind=activation') && String(url).includes('scope=mine'))).toBe(true));
  });

  it('keeps staff on permitted routes and moves focus from an unmounted workbench shortcut', async () => {
    const user = userEvent.setup();
    window.history.replaceState(null, '', '/business/my-services');
    render(<BusinessPortal session={{ username: 'staff', role_profile: 'Business Staff', preferred_language: 'en' }} />);
    const nav = within(screen.getByRole('navigation', { name: 'Business navigation' }));
    expect(nav.getAllByRole('link')).toHaveLength(3);
    expect(nav.queryByRole('link', { name: 'My services' })).toBeNull();
    expect(nav.getByRole('link', { current: 'page' }).textContent).toBe('Workbench');
    await user.click(await within(screen.getByRole('main', { name: 'Workbench' })).findByRole('button', { name: /Open checks/i }));
    expect(document.activeElement).toBe(screen.getByRole('main', { name: 'Resource checks' }));
    expect(screen.queryByRole('button', { name: 'New check' })).toBeNull();
    await user.click(nav.getByRole('link', { name: 'Activations' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => String(url).includes('kind=activation') && String(url).includes('scope=todo'))).toBe(true));
  });
});

describe('business pages', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('my services: lists rows, opens the detail and shows no numbers without samples', async () => {
    stubFetchRoutes((url) => url.includes('/quality') ? reply(200, { points: [] }) : reply(200, { items: [{ ...service, latest_rtt_ms: 12.5, latest_loss_percent: 0 }], total: 1, page: 1, page_size: 20 }));
    render(<MyServicesPage language="zh" />);
    expect(await screen.findByText('北京-武汉 MPLS')).toBeTruthy();
    expect(screen.getByText('北京站 ↔ 武汉站')).toBeTruthy();
    expect(screen.getByText('12.5 ms')).toBeTruthy();
    fireEvent.click(screen.getByText('北京-武汉 MPLS'));
    expect(await screen.findByText('该时间段没有监测样本，不显示任何数值。')).toBeTruthy();
  });

  it('my services: explains when the feature is switched off', async () => {
    stubFetchRoutes(() => reply(403, { detail: { code: 'BUSINESS_OPS_DISABLED', message: 'off' } }));
    render(<MyServicesPage language="zh" />);
    expect(await screen.findByText('业务运营未开放')).toBeTruthy();
  });

  it('request list: todo view, then a pass needs the required conclusion', async () => {
    const fetchMock = stubFetchRoutes((url, init) => {
      if (url.startsWith('/api/business/requests?')) return reply(200, { items: [row], total: 1, page: 1, page_size: 20 });
      if (url === '/api/business/requests/rc-1') return reply(200, detail());
      if (url.endsWith('/actions') && init?.method === 'POST') return reply(200, { id: 'rc-1', row_version: 4 });
      return reply(404, {});
    });
    render(<RequestListPage language="zh" kind="resource_check" />);
    expect(await screen.findByText('示例客户 资源核查')).toBeTruthy();
    expect(String(fetchMock.mock.calls[0][0])).toContain('scope=todo');
    expect(String(fetchMock.mock.calls[0][0])).toContain('kind=resource_check');
    fireEvent.click(screen.getByText('示例客户 资源核查'));
    const dialog = await screen.findByRole('dialog');
    await within(dialog).findByText('处理记录');
    fireEvent.click(within(dialog).getByRole('button', { name: '提交核查结论' }));
    fireEvent.click(within(dialog).getByRole('button', { name: '提交' }));
    expect(await within(dialog).findByText('请填写：核查结论')).toBeTruthy();
    fireEvent.change(within(dialog).getByLabelText('核查结论（必填）'), { target: { value: 'PE1 有空闲端口' } });
    fireEvent.click(within(dialog).getByRole('button', { name: '提交' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => String(u).endsWith('/actions') && i?.method === 'POST')).toBe(true));
    const [, init] = fetchMock.mock.calls.find(([u, i]) => String(u).endsWith('/actions') && i?.method === 'POST')!;
    expect(parseJsonBody(init)).toMatchObject({ action: 'pass', expected_version: 3, result: { conclusion: 'PE1 有空闲端口' } });
    expect(new Headers(init?.headers).get('Idempotency-Key')).toBeTruthy();
  });

  it('request list: return without a reason is refused on the client', async () => {
    const fetchMock = stubFetchRoutes((url) => url.startsWith('/api/business/requests?') ? reply(200, { items: [row], total: 1, page: 1, page_size: 20 }) : reply(200, detail()));
    render(<RequestListPage language="zh" kind="resource_check" />);
    fireEvent.click(await screen.findByText('示例客户 资源核查'));
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(await within(dialog).findByRole('button', { name: '退回' }));
    fireEvent.click(within(dialog).getByRole('button', { name: '提交' }));
    expect(await within(dialog).findByText('请填写原因。')).toBeTruthy();
    expect(fetchMock.mock.calls.some(([u]) => String(u).endsWith('/actions'))).toBe(false);
  });

  it('workbench: summary counts and an empty todo state', async () => {
    stubFetchRoutes((url) => url.includes('/workbench/summary') ? reply(200, { pending_for_me: 0, open_checks: 2, open_activations: 1, my_services: 5, abnormal_services: 1 }) : reply(200, { items: [], total: 0, page: 1, page_size: 10 }));
    render(<WorkbenchPage language="zh" />);
    expect(await screen.findByText('核查进行中')).toBeTruthy();
    expect(screen.getByText('异常线路')).toBeTruthy();
    expect(await screen.findByText('没有待你处理的步骤')).toBeTruthy();
  });

  it('settings: publishing needs a group for every step', async () => {
    stubFetchRoutes((url) => {
      if (url === '/api/business/settings') return reply(200, { enabled: false });
      if (url === '/api/business/workflow-templates') return reply(200, { items: [] });
      if (url === '/api/business/assignment-groups') return reply(200, { items: [{ id: 'g1', name: '网络资源组', member_count: 2 }] });
      return reply(404, {});
    });
    render(<BusinessSettingsPage language="zh" showToast={vi.fn()} />);
    expect(await screen.findByText('两套流程都发布后才能开放销售入口。')).toBeTruthy();
    fireEvent.click(screen.getAllByRole('button', { name: '配置并发布' })[0]);
    const dialog = await screen.findByRole('dialog');
    fireEvent.click(within(dialog).getByRole('button', { name: '发布' }));
    expect(await within(dialog).findByText('每个步骤都要选择责任组。')).toBeTruthy();
  });
});
