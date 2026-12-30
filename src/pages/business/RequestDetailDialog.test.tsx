import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import RequestDetailDialog, { buildResult, passFields } from './RequestDetailDialog';
import RequestListPage from './RequestListPage';
import type { BusinessRequestDetail, RequestStep } from './api';

const ok = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' }, });

const step = (key: string, action: string, group: string): RequestStep => ({
  id: key, step_key: key, ordinal: 1, action_kind: action, attempt: 1, state: 'ready',
  group_id: 'group', group_name: group, actor_name: '', assignee_name: '', result: {},
});

const check: BusinessRequestDetail = {
  id: 'rc', request_number: 'RC-104', title: '东湖专线核查', business_kind: 'resource_check',
  status: 'completed', workflow_state: 'completed', row_version: 7, requester_username: 'sales',
  details: { customer_name: '东湖', business_type: 'internet', endpoint_a: { name: '北京' } },
  current_step: null, current_group_name: '', current_assignee_name: '', timeline: [],
  allowed_actions: [], required_fields: [], approved_revision: 3, can_start_activation: true,
  steps: [{ ...step('leader_approval', 'approve', '业务审批组'), state: 'passed' }],
  check_result: {
    revision: 3, decision: 'approved', validity: 'valid', valid_until: '2027-01-01T00:00:00Z',
    conditions: [], approved_by: 'approver', approved_at: '2026-12-12T00:00:00Z', state: 'usable',
  },
};

const activation: BusinessRequestDetail = {
  id: 'act', request_number: 'ACT-104', title: '东湖专线开通', business_kind: 'activation',
  status: 'in_progress', workflow_state: 'network_config', row_version: 8, requester_username: 'sales',
  details: check.details, steps: [step('network_config', 'execute', '网络组')],
  current_step: 'network_config', current_group_name: '网络组', current_assignee_name: '',
  allowed_actions: ['pass', 'return'], required_fields: [], timeline: [], can_link_change_order: true,
  source_check: { id: 'rc', request_number: check.request_number },
};

const fetchMock = vi.fn<(url: string, init?: RequestInit) => Promise<Response>>();
const button = (name: string) => screen.getByRole<HTMLButtonElement>('button', { name });
const click = (name: string) => fireEvent.click(button(name));
const enter = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } });
const handoff = () => within(screen.getByRole('complementary', { name: '办理指引' }));
const open = (id: string) => render(<RequestDetailDialog requestId={id} language="zh" onClose={vi.fn()} />);
const posts = () => fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST');

describe('business request handoff', () => {
  beforeEach(() => { fetchMock.mockReset(); vi.stubGlobal('fetch', fetchMock); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.clear(); sessionStorage.clear(); });
  it('starts from the list, keeps the approved revision and opens the resulting activation', async () => {
    const row = { ...check, customer_name: '东湖', created_at: '2026-12-12T00:00:00Z' };
    const created = { id: 'act', request_number: activation.request_number, workflow_state: activation.workflow_state };
    let started = false;
    fetchMock.mockImplementation(async (url) => {
      if (url.startsWith('/api/business/requests?')) return ok({ items: [row], total: 1, page: 1, page_size: 20 });
      if (url === '/api/business/requests/rc') return ok(started ? { ...check, can_start_activation: false, activation: created } : check);
      if (url.endsWith('/rc/activations')) { started = true; return ok(created); }
      if (url.endsWith('/requests/act')) return ok({ ...activation, allowed_actions: [], can_link_change_order: false });
      throw new Error(url);
    });
    render(<RequestListPage language="zh" kind="resource_check" defaultScope="mine" />);
    fireEvent.click(await screen.findByText(check.title));
    fireEvent.click(await screen.findByRole('button', { name: '发起开通实施' }));
    enter('合同编号', ' HT-04 ');
    click('确认发起');
    await screen.findByText('已发起开通 ACT-104。');
    expect(posts()).toHaveLength(1);
    expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({ approved_revision: 3, contract_ref: 'HT-04', order_ref: '' });
    expect(new Headers(posts()[0][1]?.headers).get('Idempotency-Key')).toMatch(/^biz_/);
    fireEvent.click(await screen.findByRole('button', { name: 'ACT-104' }));
    expect(await screen.findByText('网络组 · 待认领')).toBeTruthy();
    expect(screen.queryByText('已发起开通 ACT-104。')).toBeNull();
    expect(screen.queryByText('完成并提交')).toBeNull();
    click('RC-104');
    expect(await screen.findByText('已关联开通单')).toBeTruthy();
  });
  it('shows conditions and the actual reviewer before confirmation, without creating an activation', async () => {
    const pending = { ...check, can_start_activation: false, can_confirm_conditions: true,
      check_result: { ...check.check_result, state: 'conditions_pending', decision: 'conditional', conditions: ['先扩容'] } };
    fetchMock.mockResolvedValueOnce(ok(pending)).mockResolvedValueOnce(ok({})).mockResolvedValueOnce(ok(check));
    open('rc');
    await screen.findByText('待确认附加条件');
    expect(handoff().getByText('先扩容')).toBeTruthy();
    expect(handoff().getByText(/业务审批组/)).toBeTruthy();
    expect(button('确认条件已满足').disabled).toBe(true);
    expect(screen.queryByRole('button', { name: '发起开通实施' })).toBeNull();
    enter('条件满足说明（必填）', ' 扩容完成 ');
    click('确认条件已满足');
    await screen.findByText('已确认条件满足。');
    expect(posts()[0][0]).toBe('/api/business/resource-checks/rc/conditions-met');
    expect(JSON.parse(String(posts()[0][1]?.body))).toEqual({ note: '扩容完成' });
  });
  it('does not send hidden conditions after changing the decision back to approved', () => {
    const fields = passFields(check, check.steps[0], true);
    expect(buildResult(fields, { decision: 'approved', conditions: '旧条件' })).toEqual({ decision: 'approved' });
  });
  it.each(['expired', 'failed'])('blocks starting an activation for a %s reservation even with a usable check', async (state) => {
    fetchMock.mockResolvedValueOnce(ok({ ...check, reservations: [{ id: 'r', mode: 'manual', quantity: 1, resource_type: 'pe_port', resource_id: 'PE-32', state }] }));
    open('rc');
    await screen.findByText(/请重新核查：PE-32/);
    expect(screen.queryByRole('button', { name: '发起开通实施' })).toBeNull();
    expect(posts()).toHaveLength(0);
  });
  it('blocks only passing while changes are incomplete and rechecks on refresh', async () => {
    const order = { id: 'bg', order_number: 'BG-9', title: '', status: 'running' };
    fetchMock.mockResolvedValueOnce(ok({ ...activation, change_orders: [order] }))
      .mockResolvedValueOnce(ok({ ...activation, change_orders: [{ ...order, status: 'completed' }] }));
    open('act');
    await screen.findByText(/暂不能提交：BG-9/);
    expect(button('完成并提交').disabled).toBe(true);
    expect(button('退回').disabled).toBe(false);
    click('刷新状态');
    await waitFor(() => expect(button('完成并提交').disabled).toBe(false));
    click('完成并提交');
    expect(screen.queryByLabelText(/人工证据说明/)).toBeNull();
    expect(posts()).toHaveLength(0);
  });
  it('preserves the change number on failure and clears it only after the retry succeeds', async () => {
    fetchMock.mockResolvedValueOnce(ok(activation)).mockResolvedValueOnce(ok({ detail: { code: 'CHANGE_ORDER_NOT_FOUND' } }, 422))
      .mockResolvedValueOnce(ok({})).mockResolvedValueOnce(ok(activation));
    open('act');
    await screen.findByLabelText('变更单编号');
    enter('变更单编号', 'BG-100');
    click('关联');
    await screen.findByText('未找到变更单，请核对编号后重试。');
    expect(screen.getByDisplayValue('BG-100')).toBeTruthy();
    enter('变更单编号', 'BG-101');
    click('关联');
    await waitFor(() => expect(screen.queryByDisplayValue('BG-101')).toBeNull());
    expect(posts()).toHaveLength(2);
    expect(JSON.parse(String(posts()[1][1]?.body))).toEqual({ order_number: 'BG-101' });
  });
  it('closes a conflicted draft; a failed refresh is read-only and retry respects revoked access', async () => {
    fetchMock.mockResolvedValueOnce(ok(activation)) .mockResolvedValueOnce(ok({ detail: { code: 'VERSION_CONFLICT' } }, 409))
      .mockResolvedValueOnce(ok({}, 500)).mockResolvedValueOnce(ok({}, 403));
    open('act');
    fireEvent.click(await screen.findByRole('button', { name: '退回' }));
    enter('原因（必填）', '现场缺少记录');
    click('提交');
    await screen.findByText('刷新失败，当前显示的内容可能已过期。');
    expect(screen.queryByDisplayValue('现场缺少记录')).toBeNull();
    expect(button('退回').disabled).toBe(true);
    click('重试');
    await screen.findByText('无权访问');
    expect(screen.queryByText(activation.title)).toBeNull();
    expect(posts()).toHaveLength(1);
  });
  it('requires an archive reference and reflects delivery without assuming monitoring is healthy', async () => {
    const archive = { ...activation, workflow_state: 'commercial_archive', current_step: 'commercial_archive',
      steps: [step('commercial_archive', 'archive', '商务组')], current_group_name: '商务组',
      required_fields: ['archive_no'], can_link_change_order: false };
    fetchMock.mockResolvedValueOnce(ok(archive)).mockResolvedValueOnce(ok({}))
      .mockResolvedValueOnce(ok({ ...archive, workflow_state: 'completed', steps: [], allowed_actions: [], delivery: { service_id: 'svc', service_code: 'SVC-104' } }));
    open('act');
    fireEvent.click(await screen.findByRole('button', { name: '归档' }));
    click('提交');
    expect(screen.getByText('请填写：归档编号')).toBeTruthy();
    expect(posts()).toHaveLength(0);
    enter('归档编号（必填）', 'AR-104');
    click('提交');
    await screen.findByText('线路已交付');
    expect(JSON.parse(String(posts()[0][1]?.body))).toMatchObject({ expected_version: 8, result: { archive_no: 'AR-104' } });
    expect(screen.queryByRole('link', { name: '查看我的线路' })).toBeNull();
    expect(screen.queryByText('正常')).toBeNull();
  });
  it('offers the existing personal services route to Sales with a delivery only', async () => {
    localStorage.setItem('netops_token', 'test');
    sessionStorage.setItem('netops_session_snapshot', JSON.stringify({ username: 'sales', role_profile: 'Sales' }));
    fetchMock.mockResolvedValueOnce(ok({ ...activation, workflow_state: 'completed', steps: [], allowed_actions: [],
      can_link_change_order: false, delivery: { service_id: 'svc', service_code: 'SVC-104' } }));
    open('act');
    const link = await screen.findByRole('link', { name: '查看我的线路' });
    expect(link.getAttribute('href')).toBe('/business/my-services');
    expect(handoff().getByText('SVC-104')).toBeTruthy();
  });
  it('passes an AbortSignal to getRequest and aborts it on unmount', async () => {
    let seenSignal: AbortSignal | undefined;
    fetchMock.mockImplementation((_url, init) => {
      seenSignal = init?.signal as AbortSignal | undefined;
      return new Promise(() => {});
    });
    const view = open('rc');
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    expect(seenSignal).toBeDefined();
    expect(seenSignal?.aborted).toBe(false);
    view.unmount();
    expect(seenSignal?.aborted).toBe(true);
  });
});

