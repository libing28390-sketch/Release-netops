import React from 'react';
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import MyServicesPage from './MyServicesPage';

const response = (body: unknown, status = 200) => Promise.resolve(new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } }));

const line = (id: string, monitoring_status: string, delivery_status = 'delivered') => ({
  id, name: '线路-' + id, service_code: 'WAN-' + id, service_type: 'l3vpn', status: 'active',
  monitoring_status, delivery_status, customer_name: '测试客户',
});
const list = (...items: ReturnType<typeof line>[]) => response({ items, total: items.length, page: 1, page_size: 20 });

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe('Sales service handover', () => {
  it('separates delivery, missing monitoring, stale data and genuine incidents', async () => {
    vi.stubGlobal('fetch', vi.fn((url: string) => String(url).includes('/quality')
      ? response({ points: [] })
      : list(line('A', 'not_configured'), line('B', 'stale', 'legacy'), line('C', 'down'), line('D', 'degraded'), line('E', 'unknown'), line('F', 'normal'))));
    render(<MyServicesPage language="zh" />);
    const first = await screen.findByText('线路-A');
    const row = within(first.closest('tr')!);
    expect(row.getByText('已交付')).toBeTruthy();
    expect(row.getByText('监控未配置')).toBeTruthy();
    expect(row.queryByText('正常')).toBeNull();
    expect(screen.getByText('存量线路')).toBeTruthy();
    expect(screen.getByText('数据过期')).toBeTruthy();
    expect(screen.getByText('状态未知')).toBeTruthy();
    expect(screen.getByText(/本页中断或质量下降 2 条/)).toBeTruthy();
    fireEvent.click(first);
    expect(await screen.findByText(/请将业务编号发给运维/)).toBeTruthy();
    expect(await screen.findByText(/该时间段没有监测样本/)).toBeTruthy();
  });
  it('distinguishes no assignments from no matches and resets the search', async () => {
    vi.stubGlobal('fetch', vi.fn(() => list()));
    render(<MyServicesPage language="zh" />);
    expect((await screen.findByRole('link', { name: '查看开通进度' })).getAttribute('href')).toBe('/business/activations');
    const input = screen.getByRole('searchbox');
    fireEvent.change(input, { target: { value: 'no match' } });
    fireEvent.keyDown(input, { key: 'Enter' });
    fireEvent.click(await screen.findByRole('button', { name: '清除搜索条件' }));
    expect((input as HTMLInputElement).value).toBe('');
    expect(await screen.findByText('目前没有分配给你的线路')).toBeTruthy();
  });
  it('retries failed history without treating invalid readings as an outage or as zero loss', async () => {
    let tries = 0;
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (!String(url).includes('/quality')) return list(line('A', 'unknown'));
      if (++tries === 1) return response({}, 500);
      return response({ points: [{ valid: false, loss_percent: 100, rtt_ms: 15 }] });
    }));
    render(<MyServicesPage language="zh" />);
    fireEvent.click(await screen.findByText('线路-A'));
    fireEvent.click(await screen.findByRole('button', { name: '重试' }));
    expect(await screen.findByText(/该时段没有有效样本/)).toBeTruthy();
    expect(screen.queryByText('100%')).toBeNull();
    expect(tries).toBe(2);
  });
  it('surfaces myServiceChanges failure with retry UI instead of silently hiding it', async () => {
    let changeTries = 0;
    vi.stubGlobal('fetch', vi.fn((url: string) => {
      if (String(url).includes('/changes')) {
        if (++changeTries === 1) return response({}, 500);
        return response({ items: [{ id: 'ch1', service_id: 'A', change_type: 'upgrade', before_down_bps: 100_000_000, after_down_bps: 200_000_000, effective_date: '2026-12-01', reason: '扩容', ticket_ref: '', actor_username: 'ops', created_at: '2026-12-01T00:00:00Z' }] });
      }
      if (String(url).includes('/quality')) return response({ points: [] });
      return list(line('A', 'normal'));
    }));
    render(<MyServicesPage language="zh" />);
    fireEvent.click(await screen.findByText('线路-A'));
    expect(await screen.findByText('带宽与生命周期变更履历')).toBeTruthy();
    fireEvent.click(await screen.findByRole('button', { name: '重试' }));
    expect(await screen.findByText('扩容')).toBeTruthy();
    expect(changeTries).toBe(2);
  });
});

