import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { useTopology } from './useTopology';

const response = (payload: unknown) => ({ ok: true, status: 200, headers: new Headers(), json: vi.fn().mockResolvedValue(payload), }) as unknown as Response;

describe('useTopology graph loading', () => {
  let originalToken: string | null;
  beforeEach(() => {
    originalToken = localStorage.getItem('netops_token');
    localStorage.setItem('netops_token', 'test-token');
    vi.stubGlobal('fetch', vi.fn(async (input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes('/api/topology/links?')) {
        return response({ links: [], unmanaged_nodes: [], unmanaged_links: [] });
      }
      if (url === '/api/topology/sites') return response({ items: [] });
      return response({ nodes: [], edges: [] });
    }));
  });
  afterEach(() => {
    cleanup();
    if (originalToken === null) localStorage.removeItem('netops_token');
    else localStorage.setItem('netops_token', originalToken);
    vi.unstubAllGlobals();
  });
  it('loads links and site summaries first, then loads the graph when a site is opened', async () => {
    const { result } = renderHook(() => useTopology({ devices: [], language: 'en', showToast: vi.fn(), isAuthenticated: true, enabled: true, }));
    await waitFor(() => {
      expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/api/topology/links?'), expect.anything());
      expect(fetch).toHaveBeenCalledWith('/api/topology/sites', expect.anything());
    });
    expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/api/topology/links?'), expect.anything());
    expect(fetch).toHaveBeenCalledWith('/api/topology/sites', expect.anything());
    expect(fetch).not.toHaveBeenCalledWith(expect.stringContaining('/api/topology/graph?'), expect.anything());
    vi.mocked(fetch).mockClear();
    act(() => result.current.setTopologySiteFilter('site-1'));
    await waitFor(() => { expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/api/topology/graph?'), expect.anything()); });
  });
  it('aborts a superseded view and ignores a response body that finishes after the new view', async () => {
    let releaseOld: (payload: unknown) => void = () => {};
    const oldBody = new Promise((resolve) => { releaseOld = resolve; });
    const sitesPayload = { items: [{ site_id: 'site-new', name: 'New' }] };
    let oldSignal: AbortSignal | null | undefined;
    let siteReads = 0;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/topology/sites') {
        if (siteReads++ === 0) {
          oldSignal = init?.signal;
          return { ...response({}), json: () => oldBody } as Response;
        }
        return response(sitesPayload);
      }
      return response(url.includes('/graph?') ? { nodes: [], edges: [] } : { links: [] });
    });
    const { result } = renderHook(() => useTopology({ devices: [], language: 'en', showToast: vi.fn(), isAuthenticated: true, enabled: true, }));
    await waitFor(() => expect(siteReads).toBe(1));
    act(() => result.current.setTopologySiteFilter('site-new'));
    await waitFor(() => expect(result.current.topologySites).toEqual(sitesPayload.items));
    await act(async () => { releaseOld({ items: [{ site_id: 'site-old', name: 'Old' }] }); });
    expect(result.current.topologySites).toEqual(sitesPayload.items);
    expect(oldSignal?.aborted).toBe(true);
    expect(result.current.topologyDataError).toBe('');
  });
  it('clears the prior session and suppresses a late fetch rejection after disabling the view', async () => {
    let releaseLinks: (err: Error) => void = () => {};
    let pendingSignal: AbortSignal | null | undefined;
    let linkReads = 0;
    const links = new Promise<Response>((_, reject) => { releaseLinks = reject; });
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      if (String(input).includes('/links?')) {
        if (linkReads++ === 0) return response({ links: [] });
        pendingSignal = init?.signal;
        return links;
      }
      return response({ items: [{ site_id: 'prior-session' }] });
    });
    const showToast = vi.fn();
    const { result, rerender } = renderHook(({ enabled }) => useTopology({
      devices: [], language: 'en', showToast, isAuthenticated: enabled, enabled,
    }), { initialProps: { enabled: true } });
    await waitFor(() => expect(result.current.topologySites).toEqual([{ site_id: 'prior-session' }]));
    let refresh: Promise<void> | undefined;
    act(() => { refresh = result.current.handleRefreshTopologyData(); });
    await waitFor(() => expect(linkReads).toBe(2));
    rerender({ enabled: false });
    await act(async () => { releaseLinks(new Error('late connection error')); await refresh; });
    expect(pendingSignal?.aborted).toBe(true);
    expect(result.current.topologySites).toEqual([]);
    expect(result.current.topologyDataError).toBe('');
    expect(showToast).not.toHaveBeenCalled();
  });
});

