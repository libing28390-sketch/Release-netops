// @vitest-environment jsdom
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import PasswordRotationPanel from './PasswordRotationPanel';

const jsonRes = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

describe('PasswordRotationPanel policy controls', () => {
  beforeEach(() => { localStorage.setItem('netops_token', 'test-token'); });
  afterEach(() => { cleanup(); localStorage.removeItem('netops_token'); vi.unstubAllGlobals(); vi.useRealTimers(); });
  it('displays effective rotation policy, edits policy via modal, and requires confirmation to enable auto-rotation', async () => {
    let policyState = {
      auto_rotate_enabled: false,
      interval_days: 90,
      notify_days: 14,
      included_roles: ['admin'],
      updated_by: 'system',
      updated_at: '2026-11-20T00:00:00Z',
      next_scheduled_run_at: null as string | null,
    };
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/devices/rotation/status')) {
        return jsonRes({ success: true, data: [] });
      }
      if (url.endsWith('/api/devices/rotation/policy') && (!init?.method || init.method === 'GET')) {
        return jsonRes({ success: true, data: policyState });
      }
      if (url.endsWith('/api/devices/rotation/policy') && init?.method === 'PUT') {
        const body = JSON.parse(String(init.body || '{}'));
        policyState = {...policyState, ...body, next_scheduled_run_at: body.auto_rotate_enabled ? '2026-11-21T03:00:00Z' : null,};
        return jsonRes({ success: true, data: policyState });
      }
      if (url.endsWith('/api/devices/rotation/policy/impact')) {
        return jsonRes({
          success: true,
          data: {total_devices: 5, expired_accounts_count: 2, expiring_soon_accounts_count: 1, included_roles: policyState.included_roles, schedule_window: '03:00',},
        });
      }
      return jsonRes({ success: true, data: [] });
    });
    vi.stubGlobal('fetch', fetchMock);
    render(<PasswordRotationPanel language="zh" currentUser={{ role: 'Administrator' }} />);
    expect(await screen.findByText(/定时自动更新：已关闭（到期后需手动轮换）/)).toBeTruthy();
    // Open policy config modal and save updated settings
    fireEvent.click(screen.getByRole('button', { name: '策略配置' }));
    expect(await screen.findByText('凭据轮换策略配置')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '保存策略' }));
    await waitFor(() => { expect(fetchMock.mock.calls.some(([u, init]) => String(u).endsWith('/api/devices/rotation/policy') && init?.method === 'PUT')).toBe(true); });
    // Click enable auto-rotation -> opens impact preview confirmation modal
    fireEvent.click(screen.getByRole('button', { name: '开启自动更新' }));
    expect(await screen.findByText('确认开启定时自动更新密码？')).toBeTruthy();
    expect(await screen.findByText(/当前已过期账号数：2/)).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '确认开启' }));
    expect(await screen.findByText(/定时自动更新：已开启/)).toBeTruthy();
  });

  it('surfaces HTTP 403/500 rotation status errors instead of showing empty state', async () => {
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      if (String(input).endsWith('/api/devices/rotation/status')) {
        return jsonRes({ success: false, detail: 'Forbidden rotation access' }, 403);
      }
      return jsonRes({ success: true, data: { notify_days: 14 } });
    }));
    render(<PasswordRotationPanel language="zh" currentUser={{ role: 'Administrator' }} />);
    expect(await screen.findByText('状态加载失败')).toBeTruthy();
    expect(screen.getByText('Forbidden rotation access')).toBeTruthy();
  });

  it('uses policy.notify_days for KPI counts, filters, and row badges', async () => {
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/devices/rotation/status')) {
        return jsonRes({
          success: true,
          data: [{
            id: 'd1',
            hostname: 'sw-1',
            ip_address: '10.0.0.1',
            platform: 'cisco_ios',
            auth_model: 'local',
            normal_username: '',
            normal_password_last_rotated: '',
            normal_password_expires_at: '',
            normal_password_days_remaining: null,
            normal_password_expired: false,
            admin_username: 'admin',
            admin_password_last_rotated: '2026-10-01T00:00:00Z',
            admin_password_expires_at: '2027-01-01T00:00:00Z',
            admin_password_days_remaining: 10,
            admin_password_expired: false,
            enable_password_last_rotated: '',
            enable_password_expires_at: '',
            enable_password_days_remaining: null,
            enable_password_expired: false,
          }],
        });
      }
      if (url.endsWith('/api/devices/rotation/policy')) {
        return jsonRes({ success: true, data: { auto_rotate_enabled: false, interval_days: 90, notify_days: 7, included_roles: ['admin'] } });
      }
      return jsonRes({ success: true, data: [] });
    }));
    render(<PasswordRotationPanel language="zh" currentUser={{ role: 'Administrator' }} />);
    expect((await screen.findAllByText('sw-1')).length).toBeGreaterThan(0);
    expect(screen.getByRole('button', { name: '即将过期: 0 · ≤7D' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '状态正常: 1 · 安全' })).toBeTruthy();
    expect(screen.queryByText('剩余 10 天')).toBeNull();
  });

  it('auto-hides revealed secrets after 30 seconds and cancels bulk rotation polling on unmount', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let progressCalls = 0;
    let progressSignal: AbortSignal | undefined;
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith('/api/devices/rotation/status')) {
        return jsonRes({
          success: true,
          data: [{
            id: 'd1',
            hostname: 'sw-1',
            ip_address: '10.0.0.1',
            platform: 'cisco_ios',
            auth_model: 'local',
            normal_username: '',
            normal_password_last_rotated: '',
            normal_password_expires_at: '',
            normal_password_days_remaining: null,
            normal_password_expired: false,
            admin_username: 'admin',
            admin_password_last_rotated: '2026-10-01T00:00:00Z',
            admin_password_expires_at: '2027-01-01T00:00:00Z',
            admin_password_days_remaining: 30,
            admin_password_expired: false,
            enable_password_last_rotated: '',
            enable_password_expires_at: '',
            enable_password_days_remaining: null,
            enable_password_expired: false,
          }],
        });
      }
      if (url.endsWith('/api/devices/rotation/policy')) {
        return jsonRes({ success: true, data: { auto_rotate_enabled: false, interval_days: 90, notify_days: 14, included_roles: ['admin'] } });
      }
      if (url.includes('/reveal-password')) {
        return jsonRes({ success: true, data: { password: 'top-secret-value' } });
      }
      if (url.includes('/rotate-all?')) {
        return jsonRes({ success: true, data: { run_id: 'run-1' } });
      }
      if (url.includes('/rotate-all/run-1/progress')) {
        progressCalls += 1;
        progressSignal = init?.signal as AbortSignal | undefined;
        return jsonRes({ success: true, data: { status: 'running', total: 2, done: 1, rotated: 1, failed: 0 } });
      }
      return jsonRes({ success: true, data: [] });
    }));
    const view = render(<PasswordRotationPanel language="zh" currentUser={{ role: 'Administrator' }} />);
    fireEvent.click(await screen.findByRole('button', { name: '查看凭据密码' }));
    expect(await screen.findByText('top-secret-value')).toBeTruthy();

    await act(async () => { await vi.advanceTimersByTimeAsync(30_000); });
    await waitFor(() => expect(screen.queryByText('top-secret-value')).toBeNull());

    fireEvent.click(screen.getByRole('button', { name: '批量轮换' }));
    fireEvent.click(screen.getByRole('button', { name: '确认执行' }));
    await act(async () => { await vi.advanceTimersByTimeAsync(1600); });
    await waitFor(() => expect(progressCalls).toBeGreaterThanOrEqual(1));
    const beforeUnmount = progressCalls;
    view.unmount();
    await act(async () => { await vi.advanceTimersByTimeAsync(5000); });
    expect(progressCalls).toBe(beforeUnmount);
    expect(progressSignal?.aborted ?? true).toBe(true);
  });

  it('renders mobile credential cards without a wide table on <768px viewports', async () => {
    vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
      matches: query.includes('max-width: 767px'),
      media: query,
      onchange: null,
      addEventListener: vi.fn(),
      removeEventListener: vi.fn(),
      addListener: vi.fn(),
      removeListener: vi.fn(),
      dispatchEvent: vi.fn(),
    })));
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.endsWith('/api/devices/rotation/status')) {
        return jsonRes({
          success: true,
          data: [{
            id: 'd-mob',
            hostname: 'mob-core-01',
            ip_address: '10.2.0.1',
            platform: 'cisco_ios',
            auth_model: 'local',
            normal_username: '',
            normal_password_last_rotated: '',
            normal_password_expires_at: '',
            normal_password_days_remaining: null,
            normal_password_expired: false,
            admin_username: 'netadmin',
            admin_password_last_rotated: '2026-10-01T00:00:00Z',
            admin_password_expires_at: '2027-01-01T00:00:00Z',
            admin_password_days_remaining: 25,
            admin_password_expired: false,
            enable_password_last_rotated: '',
            enable_password_expires_at: '',
            enable_password_days_remaining: null,
            enable_password_expired: false,
          }],
        });
      }
      if (url.endsWith('/api/devices/rotation/policy')) {
        return jsonRes({ success: true, data: { auto_rotate_enabled: false, interval_days: 90, notify_days: 14, included_roles: ['admin'] } });
      }
      return jsonRes({ success: true, data: [] });
    }));

    render(<PasswordRotationPanel language="zh" currentUser={{ role: 'Administrator' }} />);
    expect(await screen.findByText('mob-core-01')).toBeTruthy();
    expect(document.querySelector('table')).toBeNull();
    expect(screen.getByText('netadmin')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '查看详情' }));
    expect(screen.getByRole('button', { name: '收起详情' })).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: '查看设备列表' }));
    expect(await screen.findByRole('dialog')).toBeTruthy();
    expect(document.querySelector('table')).toBeNull();
  });
});

