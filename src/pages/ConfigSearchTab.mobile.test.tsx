import React from 'react';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import { afterEach, expect, it, vi } from 'vitest';
import { apiRequest } from '../api/http';
import { useIsMobile } from '../hooks/useIsMobile';
import ConfigSearchTab from './ConfigSearchTab';

vi.mock('../hooks/useIsMobile', () => ({ useIsMobile: vi.fn() }));
vi.mock('../hooks/useApiQuery', () => ({ useApiQuery: () => ({ data: [], refetch: vi.fn() }) }));
vi.mock('../api/http', () => ({ apiRequest: vi.fn(), authHeaders: vi.fn() }));

afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});

it.each([true, false])('shows submit button and searches immediately from a quick example with mobile=%s', async mobile => {
  vi.mocked(useIsMobile).mockReturnValue(mobile);
  vi.mocked(apiRequest).mockRejectedValue(new Error('Search unavailable'));
  render(<MemoryRouter><ConfigSearchTab t={key => key} /></MemoryRouter>);
  const input = screen.getByPlaceholderText(/输入 IP/);
  const submit = screen.getByRole('button', { name: '搜索' });
  expect(submit.hasAttribute('disabled')).toBe(true);
  if (mobile) {
    expect(document.activeElement).not.toBe(input);
  } else {
    expect(document.activeElement).toBe(input);
  }
  fireEvent.click(screen.getByRole('button', { name: 'OSPF' }));
  expect(await screen.findByText('Search unavailable')).toBeTruthy();
  expect(apiRequest).toHaveBeenCalledWith('/api/configs/search/query', expect.objectContaining({
    method: 'POST', body: expect.stringContaining('"query":"ospf"'),
  }));
});

it('auto-runs search on mount when URL ?q= is present and immediately re-queries on facet click', async () => {
  vi.mocked(useIsMobile).mockReturnValue(false);
  vi.mocked(apiRequest).mockResolvedValue({
    query: 'ospf',
    interpretation: { search_type: 'PROTOCOL', normalized_query: 'ospf', title: 'OSPF', description: 'Protocol', warnings: [] },
    scope: 'LATEST_VALID_RUNNING',
    summary: { devices: 1, snapshots: 1, matches: 1, searched_snapshots: 1, index_updates: 0, objects: 1, duration_ms: 5, truncated: false },
    facets: { vendor: [{ value: 'Cisco', count: 1 }] },
    page: 1,
    page_size: 20,
    total: 1,
    total_pages: 1,
    results: [
      {
        snapshot_id: 'snap-1',
        device_id: 'dev-1',
        hostname: 'r1',
        ip_address: '10.0.0.1',
        vendor: 'Cisco',
        platform: 'Cisco',
        site: 'HQ',
        role: 'HQ',
        snapshot_time: '2026-10-07T02:00:00Z',
        trigger: 'manual',
        integrity_status: 'verified',
        config_type: 'running',
        total_matches: 1,
        matches: [{ line: 10, content: 'router ospf 1', context: [], match_reason: 'protocol', object_type: 'routing', object_key: 'ospf 1', score: 1 }],
        score: 1,
        first_seen: '',
        last_seen: '',
        occurrence_count: 1,
      },
    ],
  });

  render(<MemoryRouter initialEntries={['/config/search?q=ospf']}><ConfigSearchTab t={key => key} /></MemoryRouter>);

  const facetBtn = await screen.findByRole('button', { name: /^Cisco\s*1$/ });
  expect(apiRequest).toHaveBeenCalledTimes(1);

  fireEvent.click(facetBtn);
  expect(apiRequest).toHaveBeenCalledTimes(2);
  expect(apiRequest).toHaveBeenLastCalledWith('/api/configs/search/query', expect.objectContaining({
    method: 'POST',
    body: expect.stringContaining('"vendors":["Cisco"]'),
  }));
  const filtersBtn = screen.getByRole('button', { name: /筛选/ });
  expect(filtersBtn.className).toContain('border-cyan-300');
});
