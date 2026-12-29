import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import ConfigBackupTab, { DateRangeCalendar } from './ConfigBackupTab';

const jsonResponse = (payload: unknown, ok = true, status = 200) =>
  ({ ok, status, json: vi.fn().mockResolvedValue(payload) }) as unknown as Response;

describe('Config backup date range calendar', () => {
  it('labels dates, reflects the active quick range, and preserves range selection', () => {
    const onChange = vi.fn();
    render( <DateRangeCalendar start="2026-10-01" end="2026-10-07" today="2026-10-07" zh={false} onChange={onChange} />,);
    expect(screen.getByText('October 2026').getAttribute('aria-live')).toBe('polite');
    expect(screen.getByRole('button', { name: 'October 2, 2026' })).toBeTruthy();
    expect(screen.getByRole('button', { name: 'October 1, 2026' }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: 'Last 7d' }).getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: 'Next month' }).hasAttribute('disabled')).toBe(true);
    fireEvent.click(screen.getByRole('button', { name: 'October 2, 2026' }));
    expect(onChange).toHaveBeenCalledWith('2026-10-02', '');
    fireEvent.click(screen.getByRole('button', { name: 'Previous month' }));
    expect(screen.getByText('September 2026')).toBeTruthy();
  });
  it('localizes the calendar navigation and date names', () => {
    render( <DateRangeCalendar start="2026-10-01" end="" today="2026-10-07" zh onChange={vi.fn()} />,);
    expect(screen.getByRole('button', { name: '上个月' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '2026年10月2日' })).toBeTruthy();
    expect(screen.getByRole('button', { name: '近7天' }).getAttribute('aria-pressed')).toBe('false');
  });
});

describe('ConfigBackupTab compact layout & logic', () => {
  beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn());
  });
  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  const makeProps = () => ({
    t: (k: string) => k,
    language: 'en',
    isTakingSnapshot: false,
    onBackupAllOnline: vi.fn(),
    onBackupDevice: vi.fn(),
    onNavigateToDiff: vi.fn(),
    showToast: vi.fn(),
  });

  it('renders compact summary strip with expandable storage pill and collapses >6 sites prioritizing abnormal first', async () => {
    const sites = [
      { site: 'Site-A', total: 5, success: 5, failed: 0, skipped: 0, unknown: 0 },
      { site: 'Site-B', total: 4, success: 4, failed: 0, skipped: 0, unknown: 0 },
      { site: 'Site-C', total: 3, success: 3, failed: 0, skipped: 0, unknown: 0 },
      { site: 'Site-D', total: 2, success: 2, failed: 0, skipped: 0, unknown: 0 },
      { site: 'Site-E', total: 6, success: 6, failed: 0, skipped: 0, unknown: 0 },
      { site: 'Site-F', total: 2, success: 2, failed: 0, skipped: 0, unknown: 0 },
      { site: 'Site-Z-Broken', total: 5, success: 3, failed: 2, skipped: 0, unknown: 0 },
    ];
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.startsWith('/api/storage/status')) {
        return jsonResponse({
          backend: 'local', provider: 'local', endpoint: '', bucket: '', status: 'ready',
          health_ok: true, health_message: 'ok', checked_at: '2026-10-07T00:00:00Z',
          configuration_source: 'default', counts: { ready: 42, pending: 0, error: 0, legacy: 0, spool: 0 },
          recent_errors: [],
        });
      }
      return jsonResponse({
        total: 1,
        items: [{
          id: 'run-1', trigger: 'manual', author: 'ops', status: 'partial',
          started_at: '2026-10-07T02:00:00Z', total_devices: 27, success_count: 25, failed_count: 2, skipped_count: 0,
          site_summary: sites,
        }],
      });
    });

    render(
      <MemoryRouter initialEntries={['/config/backup']}>
        <ConfigBackupTab {...makeProps()} />
      </MemoryRouter>,
    );

    await waitFor(() => expect(screen.getByText('93%')).toBeTruthy());
    // Storage detail drawer is collapsed by default when healthy
    expect(screen.queryByText('Spool')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Local · OK 42/i }));
    expect(screen.getByText('Spool')).toBeTruthy();

    // Abnormal site prioritized into top 6, while 7th healthy site is collapsed behind toggle
    expect(screen.getByTitle('Site-Z-Broken')).toBeTruthy();
    expect(screen.queryByTitle('Site-F')).toBeNull();
    const toggleBtn = screen.getByRole('button', { name: /Show all 7 sites/i });
    expect(toggleBtn).toBeTruthy();
    fireEvent.click(toggleBtn);
    expect(screen.getByRole('button', { name: /^Collapse$/i })).toBeTruthy();
    expect(screen.getByTitle('Site-F')).toBeTruthy();
  });

  it('opens ?run_id= deep-link directly even when run is not in page 1', async () => {
    const requestedUrls: string[] = [];
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      requestedUrls.push(url);
      if (url.startsWith('/api/storage/status')) {
        return jsonResponse({
          backend: 'local', provider: 'local', endpoint: '', bucket: '', status: 'ready',
          health_ok: true, health_message: 'ok', checked_at: '', configuration_source: 'default',
          counts: { ready: 1, pending: 0, error: 0, legacy: 0, spool: 0 }, recent_errors: [],
        });
      }
      if (url.startsWith('/api/configs/backup-runs/run-deep-99')) {
        return jsonResponse({
          run: {
            id: 'run-deep-99', trigger: 'scheduled', author: 'system', status: 'completed',
            started_at: '2026-09-01T02:00:00Z', total_devices: 1, success_count: 1, failed_count: 0, skipped_count: 0,
            site_summary: [],
          },
          devices: [], total: 0, page: 1, page_size: 10,
        });
      }
      return jsonResponse({ total: 1, items: [] });
    });

    render(
      <MemoryRouter initialEntries={['/config/backup?run_id=run-deep-99&status=failed']}>
        <ConfigBackupTab {...makeProps()} />
      </MemoryRouter>,
    );

    await waitFor(() => {
      expect(requestedUrls.some((u) => u.includes('/api/configs/backup-runs/run-deep-99') && u.includes('status=failed'))).toBe(true);
    });
  });
});

