import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { BusinessRequestPanel, BusinessWorkbench, ResourceCheckForm, workflowStateLabel } from './BusinessRequests';

const json = (status: number, body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }));

const detail = {
  id: 'r1', request_number: 'RC-20261210-000001', business_kind: 'resource_check', title: '北京-武汉 资源核查',
  workflow_state: 'network_check', row_version: 3, details: {},
  steps: [{ id: 's1', step_key: 'network_check', attempt: 1, state: 'ready' }],
  current_step: 'network_check', allowed_actions: ['claim', 'pass', 'return', 'reject'], required_fields: ['conclusion'],
};

describe('business requests UI', () => {
  let fetchMock: ReturnType<typeof vi.fn>;
  beforeEach(() => { fetchMock = vi.fn(); vi.stubGlobal('fetch', fetchMock); });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('labels workflow states without inventing values', () => {
    expect(workflowStateLabel('leader_approval', true)).toBe('领导审核');
    expect(workflowStateLabel('returned', true)).toBe('已退回待补充');
    expect(workflowStateLabel(null, true)).toBe('—');
  });

  it('validates the resource check form before sending, then sends integer bps', async () => {
    const onCreated = vi.fn();
    fetchMock.mockImplementation(() => json(201, { id: 'r1' }));
    render(<ResourceCheckForm zh onCreated={onCreated} onCancel={vi.fn()} />);
    fireEvent.click(screen.getByRole('button', { name: '提交核查' }));
    expect(screen.getByRole('alert').textContent).toContain('请完整填写');
    expect(fetchMock).not.toHaveBeenCalled();
    fireEvent.change(screen.getByLabelText('客户名称'), { target: { value: '示例客户' } });
    fireEvent.change(screen.getByLabelText('A 端'), { target: { value: '北京' } });
    fireEvent.change(screen.getByLabelText('Z 端'), { target: { value: '武汉' } });
    fireEvent.change(screen.getByLabelText('下行带宽（Mbps）'), { target: { value: '1000' } });
    fireEvent.change(screen.getByLabelText('期望开通日期'), { target: { value: '2026-12-28' } });
    fireEvent.click(screen.getByRole('button', { name: '提交核查' }));
    await waitFor(() => expect(onCreated).toHaveBeenCalled());
    const [, init] = fetchMock.mock.calls[0];
    const body = JSON.parse(init.body);
    expect(body.bandwidth_down_bps).toBe(1_000_000_000);
    expect(body.bandwidth_up_bps).toBe(100_000_000);
    expect(new Headers(init.headers).get('Idempotency-Key')).toBeTruthy();
  });

  it('only offers server-provided actions and requires a reason to return', async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) => {
      if (init?.method === 'POST') return json(200, { id: 'r1' });
      if (String(url).includes('/requests/')) return json(200, detail);
      return json(200, { items: [] });
    });
    render(<BusinessRequestPanel requestId="r1" zh onClose={vi.fn()} />);
    expect(await screen.findByText('RC-20261210-000001')).toBeTruthy();
    expect(screen.getByRole('button', { name: '通过' })).toBeTruthy();
    expect(screen.queryByRole('button', { name: '撤回' })).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: '退回' }));
    expect(screen.getByRole('alert').textContent).toContain('请填写原因');
    fireEvent.change(screen.getByLabelText('conclusion'), { target: { value: '有资源' } });
    fireEvent.click(screen.getByRole('button', { name: '通过' }));
    await waitFor(() => expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'POST')).toBe(true));
    const post = fetchMock.mock.calls.find(([, i]) => i?.method === 'POST')!;
    expect(JSON.parse(post[1].body)).toMatchObject({ action: 'pass', expected_version: 3, result: { conclusion: '有资源' } });
  });

  it('shows a version conflict in plain words', async () => {
    fetchMock.mockImplementation((url: string, init?: RequestInit) => (init?.method === 'POST'
      ? json(409, { detail: { code: 'VERSION_CONFLICT', message: 'changed' } })
      : json(200, detail)));
    render(<BusinessRequestPanel requestId="r1" zh onClose={vi.fn()} />);
    await screen.findByText('RC-20261210-000001');
    fireEvent.change(screen.getByLabelText('conclusion'), { target: { value: 'x' } });
    fireEvent.click(screen.getByRole('button', { name: '通过' }));
    expect(await screen.findByText('工单已被他人更新，已刷新，请重新操作。')).toBeTruthy();
  });

  it('workbench lists pending and own requests, and staff cannot create', async () => {
    fetchMock.mockImplementation(() => json(200, {
      pending: [{ id: 'a', request_number: 'ACT-20261210-000001', title: '开通', business_kind: 'activation',
        workflow_state: 'network_config', step_key: 'network_config' }],
      mine: [],
    }));
    render(<BusinessWorkbench zh allowCreate={false} />);
    expect(await screen.findByText('网络配置')).toBeTruthy();
    expect(screen.getByText('还没有发起过核查或开通。')).toBeTruthy();
    expect(screen.queryByRole('button', { name: '新建资源核查' })).toBeNull();
  });
});
