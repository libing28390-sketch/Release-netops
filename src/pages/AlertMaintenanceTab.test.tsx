import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import AlertMaintenanceTab from './AlertMaintenanceTab';

const response = (body: unknown, status = 200) => ({
  ok: status >= 200 && status < 300,
  status,
  headers: new Headers(),
  json: vi.fn().mockResolvedValue(body),
}) as unknown as Response;

describe('AlertMaintenanceTab', () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.removeItem('netops_token'); });
  it('shows a persistent permission state when the maintenance list is forbidden', async () => {
    const showToast = vi.fn();
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith('/api/alerts/maintenance-windows?')) {
        return Promise.resolve(response({ detail: 'Insufficient permissions' }, 403));
      }
      if (url === '/api/users') return Promise.resolve(response([]));
      return Promise.resolve(response({ items: [] }));
    }));
    render(
      <MemoryRouter>
        <AlertMaintenanceTab currentRole="Operator" language="zh" currentUsername="operator" showToast={showToast} activeAlertSection="maintenance" onNavigateAlertSection={vi.fn()} />
      </MemoryRouter>,
    );
    const permissionState = await screen.findByRole('alert');
    expect(permissionState.textContent).toContain('你没有权限查看维护期。');
    await waitFor(() => expect(showToast).toHaveBeenCalledWith('你没有权限查看维护期。', 'error'));
  });

  it('displays suppressed alert counts and loads suppressed alerts in detail modal', async () => {
    const showToast = vi.fn();
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith('/api/alerts/maintenance-windows?')) {
        return Promise.resolve(response({
          items: [
            {
              id: 'win-1',
              name: '核心升级窗口',
              target_ip: '10.0.0.1',
              target_ips: ['10.0.0.1'],
              selection_mode: 'resources',
              starts_at: '2026-12-15T12:00:00Z',
              ends_at: '2026-12-15T16:00:00Z',
              notify_user_ids: [],
              reason: '核心交换机割接',
              status: 'active',
              runtime_status: 'active',
              created_by: 'admin',
              created_at: '2026-12-15T12:00:00Z',
              updated_at: '2026-12-15T12:00:00Z',
              suppressed_count: 2,
            },
          ],
          total: 1,
          page: 1,
          page_size: 10,
        }));
      }
      if (url.startsWith('/api/alerts/maintenance-windows/win-1/suppressed-alerts')) {
        return Promise.resolve(response({
          window_id: 'win-1',
          window_name: '核心升级窗口',
          active_count: 2,
          total: 2,
          items: [
            {
              id: 'alert-1',
              severity: 'critical',
              title: 'SNMP Unreachable',
              hostname: 'CORE-SW-01',
              ip_address: '10.0.0.1',
              workflow_status: 'suppressed',
              created_at: '2026-12-15T12:05:00Z',
              resolved_at: null,
            },
          ],
        }));
      }
      if (url === '/api/users') return Promise.resolve(response([]));
      return Promise.resolve(response({ items: [] }));
    }));

    render(
      <MemoryRouter>
        <AlertMaintenanceTab currentRole="Operator" language="zh" currentUsername="admin" showToast={showToast} activeAlertSection="maintenance" onNavigateAlertSection={vi.fn()} />
      </MemoryRouter>,
    );

    const countButton = await screen.findByText('2 条');
    fireEvent.click(countButton);

    expect(await screen.findByText('SNMP Unreachable')).toBeTruthy();
    expect(screen.getByText('CORE-SW-01')).toBeTruthy();
    expect(screen.getByText('当前屏蔽中 2 条，累计命中 2 条')).toBeTruthy();
  });

  it('omits empty placeholder option for required condition logic dropdown', async () => {
    const showToast = vi.fn();
    vi.stubGlobal('fetch', vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.startsWith('/api/alerts/maintenance-windows?')) {
        return Promise.resolve(response({ items: [], total: 0, page: 1, page_size: 10 }));
      }
      if (url === '/api/users') return Promise.resolve(response([]));
      return Promise.resolve(response({ items: [] }));
    }));

    render(
      <MemoryRouter>
        <AlertMaintenanceTab currentRole="Operator" language="zh" currentUsername="admin" showToast={showToast} activeAlertSection="maintenance" onNavigateAlertSection={vi.fn()} />
      </MemoryRouter>,
    );

    fireEvent.click(await screen.findByRole('button', { name: '新建维护期' }));
    const logicSelect = await screen.findByLabelText('组合逻辑');
    const options = within(logicSelect).getAllByRole('option').map((o) => o.textContent);
    expect(options).toEqual(['满足全部', '满足任意', '都不满足']);
  });
});

