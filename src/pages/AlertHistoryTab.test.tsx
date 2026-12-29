import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, expect, it, vi } from 'vitest';
import AlertHistoryTab from './AlertHistoryTab';
import { jsonResponse } from '../test/http';

vi.mock('./useAlertSiteLabels', () => ({ useAlertSiteLabels: () => new Map() }));

afterEach(() => {
  cleanup();
  localStorage.removeItem('netops_token');
  vi.unstubAllGlobals();
});

it('coalesces a search burst and cancels the superseded history request', async () => {
  localStorage.setItem('netops_token', 'test');
  const calls: Array<{ url: string; signal: AbortSignal }> = [];
  vi.stubGlobal('fetch', async (url: string, init: RequestInit) => {
    calls.push({ url, signal: init.signal! });
    return jsonResponse({ items: [], total: 0 });
  });
  render(<AlertHistoryTab language="en" currentUsername="viewer" currentRole="Viewer"
    activeAlertSection="alert-history" showToast={vi.fn()} onNavigateAlertSection={vi.fn()} />);
  const input = screen.getByRole('searchbox');
  for (const value of ['r', 'ro', 'rou', 'rout', 'route', 'router']) {
    fireEvent.change(input, { target: { value } });
  }
  await waitFor(() => expect(calls).toHaveLength(2));
  expect(calls[0].signal.aborted).toBe(true);
  expect(calls[1].url).toContain('search=router');
});

it('renders mobile card list instead of table below 768px', async () => {
  localStorage.setItem('netops_token', 'test');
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
    vi.stubGlobal('fetch', vi.fn(async () => jsonResponse({
      items: [{
        id: 'hist-1', dedupe_key: 'd-1', source: 'network_monitor', severity: 'major',
        title: 'History BGP Down', message: 'Peer lost', hostname: 'EDGE-R1',
        created_at: '2026-10-12T00:00:00Z', workflow_status: 'resolved', notification_status: 'succeeded',
        duration_seconds: 120,
      }],
      total: 1,
    })));
    render(<AlertHistoryTab language="en" currentUsername="viewer" currentRole="Viewer"
      activeAlertSection="alert-history" showToast={vi.fn()} onNavigateAlertSection={vi.fn()} />);
    await screen.findByText('History BGP Down');
    expect(screen.queryByRole('table')).toBeNull();
    expect(screen.getByText('EDGE-R1')).toBeTruthy();
    expect(screen.getByRole('button', { name: 'View detail' })).toBeTruthy();

    const lastListQuery = () => {
      const request = vi.mocked(fetch).mock.calls.filter(([url]) => String(url).startsWith('/api/alerts?')).at(-1);
      return new URL(String(request?.[0]), window.location.origin).searchParams;
    };
    fireEvent.click(screen.getByRole('button', { name: 'Time Filter' }));
    fireEvent.click(screen.getByRole('button', { name: '7d' }));
    await waitFor(() => expect(lastListQuery().get('created_from')).toBeTruthy());
    expect(lastListQuery().get('created_to')).toBeTruthy();
    fireEvent.click(screen.getByRole('button', { name: 'Clear time range' }));
    await waitFor(() => expect(lastListQuery().has('created_from')).toBe(false));
    expect(lastListQuery().has('created_to')).toBe(false);
  } finally {
    Object.defineProperty(window, 'matchMedia', { writable: true, value: origMatchMedia });
  }
});
