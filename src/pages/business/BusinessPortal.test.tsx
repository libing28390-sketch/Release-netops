import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MyServicesView, summarizeQuality } from './BusinessPortal';
import { formatBandwidth, isBusinessProfile, monitoringStatusLabel, readBusinessSession } from '../../domain/businessProfile';

const item = {
  id: 'svc-1', service_code: 'MPLS-001', name: '北京-武汉 MPLS', service_type: 'l3vpn', status: 'active',
  customer_name: '示例客户', contracted_down_bps: 1_000_000_000, contracted_up_bps: 500_000_000,
  monitoring_status: 'not_configured',
  endpoints: [{ endpoint_key: 'a', name: '北京站' }, { endpoint_key: 'z', name: '武汉站' }],
};

const reply = (status: number, body: unknown) =>
  Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }));

describe('business profile helpers', () => {
  afterEach(() => { localStorage.clear(); sessionStorage.clear(); });

  it('recognises only the restricted business profiles', () => {
    expect(isBusinessProfile('Sales')).toBe(true);
    expect(isBusinessProfile('Business Staff')).toBe(true);
    expect(isBusinessProfile('Change Requester')).toBe(false);
    expect(isBusinessProfile(undefined)).toBe(false);
  });

  it('opens the portal only with a token and a business snapshot', () => {
    sessionStorage.setItem('netops_session_snapshot', JSON.stringify({ username: 'wang', role_profile: 'Sales' }));
    expect(readBusinessSession()).toBeNull();
    localStorage.setItem('netops_token', 't');
    expect(readBusinessSession()?.username).toBe('wang');
    sessionStorage.setItem('netops_session_snapshot', JSON.stringify({ username: 'ops', role_profile: '' }));
    expect(readBusinessSession()).toBeNull();
  });

  it('never invents bandwidth or monitoring values', () => {
    expect(formatBandwidth(1_000_000_000)).toBe('1G');
    expect(formatBandwidth(500_000_000)).toBe('500M');
    expect(formatBandwidth(null)).toBe('未填写');
    expect(monitoringStatusLabel('not_configured')).toBe('监控未配置');
    expect(monitoringStatusLabel('whatever')).toBe('状态未知');
  });

  it('summarises quality from valid samples only', () => {
    const point = (valid: boolean, rtt: number | null, loss: number | null) => ({
      observed_at: '2026-12-10T06:00:00Z', path_scope: 'ce_pe', status: 'healthy', valid, rtt_ms: rtt, loss_percent: loss,
    });
    expect(summarizeQuality([])).toEqual({ total: 0, valid: 0, coverage: null, avgRtt: null, maxLoss: null });
    expect(summarizeQuality([point(true, 10, 0), point(true, 20, 5), point(false, null, null)])).toEqual({
      total: 3, valid: 2, coverage: 67, avgRtt: 15, maxLoss: 5,
    });
  });
});

describe('MyServicesView', () => {
  let fetchMock: ReturnType<typeof vi.fn>;

  beforeEach(() => {
    fetchMock = vi.fn();
    vi.stubGlobal('fetch', fetchMock);
  });
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

  it('lists only what the API returns and opens a detail drawer', async () => {
    fetchMock.mockImplementation((url: string) => (String(url).includes('/quality')
      ? reply(200, { points: [] })
      : reply(200, { items: [{ ...item, latest_rtt_ms: 12.5, latest_loss_percent: 0 }], total: 1, page: 1, page_size: 20 })));
    render(<MyServicesView zh />);
    expect(await screen.findByText('北京-武汉 MPLS')).toBeTruthy();
    expect(screen.getByText('北京站 ↔ 武汉站')).toBeTruthy();
    expect(screen.getByText('1G / 500M')).toBeTruthy();
    expect(screen.getByText('12.5 ms')).toBeTruthy();
    fireEvent.click(screen.getByText('北京-武汉 MPLS'));
    expect(screen.getByRole('dialog', { name: '北京-武汉 MPLS' })).toBeTruthy();
    expect(await screen.findByText('该时间段没有监测样本，不显示任何数值。')).toBeTruthy();
    expect(String(fetchMock.mock.calls[0][0])).toContain('/api/business/my-services?');
  });

  it('explains when the feature is switched off', async () => {
    fetchMock.mockImplementation(() => reply(403, { detail: { code: 'BUSINESS_OPS_DISABLED' } }));
    render(<MyServicesView zh />);
    expect(await screen.findByText('业务运营功能尚未开放，请联系管理员。')).toBeTruthy();
  });

  it('shows an empty state instead of a blank table', async () => {
    fetchMock.mockImplementation(() => reply(200, { items: [], total: 0, page: 1, page_size: 20 }));
    render(<MyServicesView zh />);
    expect(await screen.findByText('目前没有分配给你的线路。')).toBeTruthy();
  });

  it('sends the search term and resets to page one', async () => {
    fetchMock.mockImplementation(() => reply(200, { items: [item], total: 1, page: 1, page_size: 20 }));
    render(<MyServicesView zh />);
    await screen.findByText('北京-武汉 MPLS');
    fireEvent.change(screen.getByLabelText('搜索业务编号、名称或客户'), { target: { value: '武汉' } });
    fireEvent.click(screen.getByRole('button', { name: '搜索' }));
    await waitFor(() => expect(String(fetchMock.mock.calls.at(-1)?.[0])).toContain('search=%E6%AD%A6%E6%B1%89'));
    expect(String(fetchMock.mock.calls.at(-1)?.[0])).toContain('page=1');
  });
});
