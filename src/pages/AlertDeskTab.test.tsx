import React from 'react';
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { MemoryRouter } from 'react-router-dom';
import AlertDeskTab from './AlertDeskTab';
import { jsonResponse, stubFetchRoutes } from '../test/http';

vi.mock('motion/react', () => ({
  AnimatePresence: ({ children }: { children: React.ReactNode }) => <>{children}</>,
  motion: { div: ({ children, ...props }: React.HTMLAttributes<HTMLDivElement>) => <div {...props}>{children}</div> },
}));
vi.mock('../components/DataTable', () => ({ DataTable: ({ children }: { children: React.ReactNode }) => <table>{children}</table> }));
vi.mock('../components/PageHero', () => ({ default: ({ title, actions }: { title: string; actions?: React.ReactNode }) => <header><h1>{title}</h1>{actions}</header> }));
vi.mock('../components/Pagination', () => ({ default: () => null }));
vi.mock('./useAlertSiteLabels', () => ({ useAlertSiteLabels: () => new Map() }));

const alertItem = (title: string, extra: Record<string, unknown> = {}) => ({
  id: `alert-${title}`, dedupe_key: `dedupe-${title}`, source: 'network_monitor', severity: 'warning',
  title, message: `Message for ${title}`, created_at: '2026-10-12T00:00:00Z', workflow_status: 'open',
  duration_seconds: 30, ...extra,
});
const listResponse = (title: string) => jsonResponse({ items: [alertItem(title)], total: 1, page: 1, page_size: 10, status_counts: { open: 1 } });
const renderAlertDesk = (showToast = vi.fn(), initialEntry = '/alerts/desk') => render(
  <MemoryRouter initialEntries={[initialEntry]}>
    <AlertDeskTab language="en" currentUsername="operator" currentRole="Operator" showToast={showToast} activeAlertSection="alerts" onNavigateAlertSection={vi.fn()} />
  </MemoryRouter>,
);

describe('AlertDeskTab search request control', () => {
  beforeEach(() => { localStorage.setItem('netops_token', 'test-token'); vi.stubGlobal('fetch', vi.fn()); });
  afterEach(() => { cleanup(); localStorage.removeItem('netops_token'); vi.unstubAllGlobals(); });

  it('opens with alert filters encoded in the dashboard link', async () => {
    vi.mocked(fetch).mockResolvedValue(listResponse('critical-open'));
    renderAlertDesk(vi.fn(), '/alerts/desk?status=open&severity=critical');
    await screen.findByText('critical-open');
    expect((screen.getByRole('combobox', { name: 'Filter alerts by severity' }) as HTMLSelectElement).value).toBe('critical');
    expect(screen.getByRole('button', { name: /Open/ }).getAttribute('aria-pressed')).toBe('true');
    const requestUrl = new URL(String(vi.mocked(fetch).mock.calls[0][0]), window.location.origin);
    expect(requestUrl.searchParams.get('status')).toBe('open');
    expect(requestUrl.searchParams.get('severity')).toBe('critical');
  });

  it('debounces rapid typing and ignores a stale response after a newer search completes', async () => {
    let resolveRouterSearch: ((value: Response) => void) | undefined;
    const fetchMock = stubFetchRoutes((_url, _init, parsed) => {
      const search = parsed.searchParams.get('search') || '';
      if (search === '') return listResponse('initial-alert');
      if (search === 'router') return new Promise<Response>((resolve) => { resolveRouterSearch = resolve; });
      if (search === 'switch') return listResponse('switch-result');
      return listResponse(`unexpected-${search}`);
    });
    renderAlertDesk();
    await screen.findByText('initial-alert');
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    const searchInput = screen.getByRole('searchbox', { name: 'Search alert title, device, interface, or IP' });
    for (const val of ['r', 'rou', 'router']) fireEvent.change(searchInput, { target: { value: val } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2), { timeout: 1000 });
    expect(new URL(String(fetchMock.mock.calls[1][0]), window.location.origin).searchParams.get('search')).toBe('router');
    expect(resolveRouterSearch).toBeTypeOf('function');
    fireEvent.change(searchInput, { target: { value: 'switch' } });
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3), { timeout: 1000 });
    await screen.findByText('switch-result');
    await act(async () => { resolveRouterSearch?.(listResponse('stale-router-result')); });
    expect(screen.getByText('switch-result')).toBeTruthy();
    expect(screen.queryByText('stale-router-result')).toBeNull();
  });

  it('shows a retryable list error instead of the empty state when the request fails', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.mocked(fetch).mockResolvedValueOnce({ ok: false, status: 503 } as Response).mockResolvedValueOnce(listResponse('recovered-alert'));
    renderAlertDesk();
    expect((await screen.findByRole('alert')).textContent).toContain('Could not load alerts.');
    expect(screen.queryByText('No alerts found for the current filter.')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    expect(await screen.findByText('recovered-alert')).toBeTruthy();
    expect(screen.queryByRole('alert')).toBeNull();
  });

  it('identifies an authorization failure as a permission state', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    vi.mocked(fetch).mockResolvedValue({ ok: false, status: 403 } as Response);
    renderAlertDesk();
    expect((await screen.findByRole('alert')).textContent).toContain('You are not authorized to view alerts');
  });

  it('shows a permission error and retry action when alert details cannot be loaded', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
    const fetchMock = stubFetchRoutes((url) => {
      if (url.includes('/activity')) return jsonResponse({ items: [] });
      if (url.includes('/api/alerts?')) return listResponse('detail-alert');
      return { ok: false, status: 403 } as Response;
    });
    renderAlertDesk();
    await screen.findByText('detail-alert');
    fireEvent.click(screen.getByRole('button', { name: 'View alert detail-alert' }));
    expect((await screen.findByRole('alert')).textContent).toContain('You are not authorized to view this alert');
    expect(screen.queryByRole('status')).toBeNull();
    const countDetailCalls = () => fetchMock.mock.calls.filter(([input]) => String(input).includes('/api/alerts/alert-detail-alert')).length;
    const before = countDetailCalls();
    fireEvent.click(screen.getByRole('button', { name: 'Retry' }));
    await waitFor(() => expect(countDetailCalls()).toBeGreaterThan(before));
  });

  it('disables batch selection for a viewer', async () => {
    vi.mocked(fetch).mockResolvedValue(listResponse('read-only'));
    render(<MemoryRouter><AlertDeskTab language="en" currentUsername="viewer" currentRole="Viewer"
      showToast={vi.fn()} activeAlertSection="alerts" onNavigateAlertSection={vi.fn()} /></MemoryRouter>);
    await screen.findByText('read-only');
    expect((screen.getByRole('button', { name: 'Select alert read-only' }) as HTMLButtonElement).disabled).toBe(true);
  });

  it('gives alert selection controls accessible names and pressed state', async () => {
    vi.mocked(fetch).mockResolvedValue(listResponse('router-down'));
    renderAlertDesk();
    await screen.findByText('router-down');
    const selectAlert = screen.getByRole('button', { name: 'Select alert router-down' });
    expect(selectAlert.getAttribute('aria-pressed')).toBe('false');
    fireEvent.click(selectAlert);
    expect(selectAlert.getAttribute('aria-pressed')).toBe('true');
    expect(screen.getByRole('button', { name: 'Select all alerts on this page' }).getAttribute('aria-pressed')).toBe('true');
  });

  it('contains focus in alert details and returns focus after Escape', async () => {
    stubFetchRoutes((url) => {
      if (url.includes('/activity')) return jsonResponse({ items: [] });
      if (url.includes('/api/alerts?')) return listResponse('router-down');
      if (url.endsWith('/api/alerts/alert-router-down')) return jsonResponse({ item: alertItem('router-down', { note: '', assignee: null }), timeline: [] });
      return { ok: false, status: 404 } as Response;
    });
    renderAlertDesk();
    await screen.findByText('router-down');
    const user = userEvent.setup();
    const openDetails = screen.getByRole('button', { name: 'View alert router-down' });
    await user.click(openDetails);
    expect(document.activeElement).toBe(await screen.findByRole('dialog', { name: 'Alert details' }));
    await user.keyboard('{Escape}');
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Alert details' })).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(openDetails));
  });

  it('renders mobile card list with workflow status badge and no table below 768px', async () => {
    const origMatchMedia = window.matchMedia;
    Object.defineProperty(window, 'matchMedia', {
      writable: true,
      value: vi.fn().mockImplementation((query: string) => ({
        matches: query.includes('max-width: 767px'),
        media: query,
        addEventListener: vi.fn(),
        removeEventListener: vi.fn(),
        addListener: vi.fn(),
        removeListener: vi.fn(),
      })),
    });
    try {
      stubFetchRoutes((url) => {
        if (url.includes('/activity')) return jsonResponse({ items: [] });
        if (url.includes('/api/alerts?')) {
          return jsonResponse({
            items: [alertItem('mobile-link-down', { severity: 'critical', workflow_status: 'investigating', hostname: 'CORE-SW-01', device_id: 'dev-1' })],
            total: 1, page: 1, page_size: 10, status_counts: { open: 1 },
          });
        }
        return jsonResponse({ item: alertItem('mobile-link-down', { severity: 'critical', workflow_status: 'investigating' }), timeline: [] });
      });
      renderAlertDesk();
      const cardTitle = await screen.findByText('mobile-link-down');
      expect(screen.queryByRole('table')).toBeNull();
      expect(screen.getByText('CORE-SW-01')).toBeTruthy();
      const card = cardTitle.closest('div.space-y-2\\.5')!;
      expect(card.textContent).toContain('Investigating');
      expect(screen.queryByText('--')).toBeNull();
    } finally {
      Object.defineProperty(window, 'matchMedia', { writable: true, value: origMatchMedia });
    }
  });
});
