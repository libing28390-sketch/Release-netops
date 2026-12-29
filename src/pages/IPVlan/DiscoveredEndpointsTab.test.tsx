// @vitest-environment jsdom
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import DiscoveredEndpointsTab from './DiscoveredEndpointsTab';

const jsonRes = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

describe('DiscoveredEndpointsTab', () => {
  beforeEach(() => { localStorage.setItem('netops_token', 'test-token'); });
  afterEach(() => { cleanup(); vi.restoreAllMocks(); localStorage.removeItem('netops_token'); vi.unstubAllGlobals(); });

  it.each([401, 403])('clears stale data and details on a background %i', async status => {
    const interval = vi.spyOn(window, 'setInterval');
    vi.spyOn(document, 'visibilityState', 'get').mockReturnValue('visible');
    const mock = vi.fn().mockResolvedValueOnce(jsonRes({
      items: [{ id: 'ep1', ip: '10.0.0.1', mac: '0011-2233-4401', source_type: 'arp', observed_at: '2026-11-11T10:00:00Z' }],
      total: 1, sites: [], vrfs: [], devices: [],
    })).mockResolvedValueOnce(jsonRes({}, status));
    vi.stubGlobal('fetch', mock);
    render(<MemoryRouter><DiscoveredEndpointsTab language="zh" t={k => k} /></MemoryRouter>);
    fireEvent.click(await screen.findByRole('button', { name: /查看详情|查看归属说明/ }));
    expect(await screen.findByRole('dialog')).toBeTruthy();
    const tick = interval.mock.calls.find(([, delay]) => delay === 60000)?.[0];
    if (typeof tick !== 'function') throw new Error('No refresh timer');
    tick();
    await screen.findByRole('alert');
    expect(screen.queryByRole('dialog')).toBeNull();
    expect(screen.queryByText('10.0.0.1')).toBeNull();
  });
  it('steps back from a stranded empty last page when total shrinks after refresh', async () => {
    let shrunk = false;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      const url = new URL(String(input), 'http://localhost');
      const page = Number(url.searchParams.get('page') || '1');
      if (page === 1) {
        return jsonRes({
          total: shrunk ? 20 : 21,
          items: [{ id: 'ep-1', ip: '10.0.0.1', mac: '0011-2233-4401', source_type: 'arp', observed_at: '2026-11-11T10:00:00Z' }],
          sites: [],
          vrfs: [],
          devices: [],
        });
      }
      return jsonRes({
        total: shrunk ? 20 : 21,
        items: shrunk ? [] : [{ id: 'ep-21', ip: '10.0.0.21', mac: '0011-2233-4421', source_type: 'arp', observed_at: '2026-11-11T10:00:00Z' }],
        sites: [],
        vrfs: [],
        devices: [],
      });
    });
    vi.stubGlobal('fetch', fetchMock);

    render(<MemoryRouter><DiscoveredEndpointsTab language="zh" t={(k) => k} /></MemoryRouter>);
    expect(await screen.findByText('10.0.0.1')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    expect(await screen.findByText('10.0.0.21')).toBeTruthy();

    shrunk = true;
    fireEvent.click(screen.getByRole('button', { name: '刷新' }));
    await waitFor(() => expect(screen.getByText('10.0.0.1')).toBeTruthy());
  });
});
