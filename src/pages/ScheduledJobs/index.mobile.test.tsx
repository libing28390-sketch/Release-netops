import React from 'react';
import { cleanup, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, describe, expect, it, vi } from 'vitest';
import ScheduledJobsTab from './index';
import { jsonResponse, stubFetchRoutes } from '../../test/http';

const stubMatchMedia = (matches: boolean) => {
  vi.stubGlobal('matchMedia', vi.fn((query: string) => ({
    matches: query === '(max-width: 767px)' ? matches : false,
    media: query,
    onchange: null,
    addListener: vi.fn(),
    removeListener: vi.fn(),
    addEventListener: vi.fn(),
    removeEventListener: vi.fn(),
    dispatchEvent: vi.fn(() => false),
  })));
};

describe('ScheduledJobsTab mobile adaptation', () => {
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
  });

  it('renders mobile job cards instead of the wide desktop table below 768px', async () => {
    stubMatchMedia(true);
    stubFetchRoutes((_url, _init, parsed) => {
      if (parsed.pathname === '/api/scheduled-jobs/system') return jsonResponse([]);
      if (parsed.pathname === '/api/scheduled-jobs') {
        return jsonResponse({
          success: true,
          data: {
            items: [{
              id: 'job-mobile-1',
              name: '每日核心备份',
              job_type: 'cron',
              action_type: 'backup',
              cron_expr: '0 2 * * *',
              scheduled_at: '',
              device_scope: 'ip',
              device_filter: '192.0.2.20',
              commands: '',
              script_id: '',
              is_config: 0,
              config_reason: '',
              enabled: 1,
              status: 'approved',
              authorization_mode: 'manual',
              created_by: 'admin',
              created_at: '2026-10-15T00:00:00Z',
              updated_by: 'admin',
              updated_at: '2026-10-16T00:00:00Z',
            }],
            total: 1,
          },
        });
      }
      return jsonResponse({ success: true, data: [] });
    });

    render(
      <MemoryRouter>
        <ScheduledJobsTab t={(key) => key} language="zh" showToast={vi.fn()} />
      </MemoryRouter>,
    );

    expect(await screen.findByTestId('scheduled-jobs-mobile-list')).toBeTruthy();
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('每日核心备份')).toBeTruthy();
    expect(screen.getByText('0 2 * * *')).toBeTruthy();
  });
});
