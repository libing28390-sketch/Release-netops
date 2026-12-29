import { act, cleanup, renderHook, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import type { Device } from '../types';
import { setApiQueryData, useApiQuery } from './useApiQuery';
import { clearTopologyIconsCache, useTopologyIcons } from './useTopologyIcons';
import { mergeTopologyDiscoveryDevices, useTopology } from './useTopology';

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
    clearTopologyIconsCache();
    if (originalToken === null) localStorage.removeItem('netops_token');
    else localStorage.setItem('netops_token', originalToken);
    vi.restoreAllMocks();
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

  it('skips duplicate /api/devices sweep on initial empty mount and ignores unmanaged:: endpoints', async () => {
    const refreshDevices = vi.fn().mockResolvedValue(undefined);
    const managedDevice = (id: string): Device => ({
      id,
      hostname: id,
      ip_address: '10.0.0.1',
      platform: 'cisco_ios',
      status: 'online',
      compliance: 'compliant',
      sn: '',
      model: '',
      version: '',
      role: 'core',
      site: 'Site A',
      site_id: 'site-a',
      uptime: '',
      connection_method: 'ssh',
      config_history: [],
    });

    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/api/topology/links?')) {
        return response({
          links: [{ id: 'l-1', source_device_id: 'dev-1', target_device_id: 'dev-2' }],
          unmanaged_nodes: [{ id: 'unmanaged::peer-1', hostname: 'ext-sw' }],
          unmanaged_links: [{ link_key: 'ul-1', source_device_id: 'dev-1', target_device_id: 'unmanaged::peer-1' }],
        });
      }
      if (url === '/api/topology/sites') return response({ items: [{ site_id: 'site-a', site_name: 'Site A' }] });
      if (url === '/api/tags/definitions') return response({ data: [] });
      return response({ nodes: [], edges: [] });
    });

    // Initial mount with empty devices (App.tsx is already fetching devices): must NOT trigger overlapping refreshDevices
    const { rerender } = renderHook(
      ({ devices }) => useTopology({
        devices,
        language: 'en',
        showToast: vi.fn(),
        isAuthenticated: true,
        enabled: true,
        refreshDevices,
      }),
      { initialProps: { devices: [] as Device[] } },
    );
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/api/topology/links?'), expect.anything()));
    expect(refreshDevices).not.toHaveBeenCalled();

    // With both managed devices present and only unmanaged::peer-1 unknown: must STILL NOT call refreshDevices
    rerender({ devices: [managedDevice('dev-1'), managedDevice('dev-2')] });
    vi.mocked(fetch).mockClear();
    rerender({ devices: [managedDevice('dev-1'), managedDevice('dev-2')] });
    expect(refreshDevices).not.toHaveBeenCalled();

    // When a real managed endpoint is missing from loaded inventory, refreshDevices triggers once
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/api/topology/links?')) {
        return response({
          links: [{ id: 'l-2', source_device_id: 'dev-1', target_device_id: 'dev-missing' }],
          unmanaged_nodes: [{ id: 'unmanaged::peer-1', hostname: 'ext-sw' }],
          unmanaged_links: [{ link_key: 'ul-1', source_device_id: 'dev-1', target_device_id: 'unmanaged::peer-1' }],
        });
      }
      if (url === '/api/topology/sites') return response({ items: [] });
      if (url === '/api/tags/definitions') return response({ data: [] });
      return response({ nodes: [], edges: [] });
    });
    const { result } = renderHook(() => useTopology({
      devices: [managedDevice('dev-1')],
      language: 'en',
      showToast: vi.fn(),
      isAuthenticated: true,
      enabled: true,
      refreshDevices,
    }));
    await waitFor(() => expect(refreshDevices).toHaveBeenCalledTimes(1));
    await act(async () => { await result.current.handleRefreshTopologyData(); });
    expect(refreshDevices).toHaveBeenCalledTimes(1);
  });

  it('does not refetch /api/topology/sites on filter changes once loaded, but refreshes on manual refresh', async () => {
    let siteCalls = 0;
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/topology/sites') {
        siteCalls += 1;
        return response({ items: [{ site_id: 'site-1', site_name: 'Site 1' }] });
      }
      if (url.includes('/api/topology/links?')) return response({ links: [] });
      if (url === '/api/tags/definitions') return response({ data: [] });
      return response({ nodes: [], edges: [] });
    });

    const { result } = renderHook(() => useTopology({
      devices: [],
      language: 'en',
      showToast: vi.fn(),
      isAuthenticated: true,
      enabled: true,
    }));
    await waitFor(() => expect(siteCalls).toBe(1));

    act(() => result.current.setTopologySiteFilter('site-1'));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/api/topology/graph?'), expect.anything()));
    act(() => result.current.setHideStaleLinks(false));
    act(() => result.current.setTopologyGraphView('all'));
    await waitFor(() => expect(fetch).toHaveBeenCalledWith(expect.stringContaining('view=all'), expect.anything()));
    expect(siteCalls).toBe(1);

    await act(async () => { await result.current.handleRefreshTopologyData(); });
    expect(siteCalls).toBe(2);
  });

  it('consumes truncated flags from /api/topology/links and /api/topology/graph', async () => {
    let mode: 'links' | 'graph' | 'clean' = 'links';
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/api/topology/links?')) {
        return response({
          links: [],
          truncated: mode === 'links',
          limit: mode === 'links' ? 20000 : null,
        });
      }
      if (url.includes('/api/topology/graph?')) {
        return response({
          nodes: [],
          edges: [],
          truncated: mode === 'graph',
          limit: mode === 'graph' ? 5000 : null,
        });
      }
      if (url === '/api/topology/sites') return response({ items: [] });
      return response({ data: [] });
    });

    const { result } = renderHook(() => useTopology({
      devices: [],
      language: 'en',
      showToast: vi.fn(),
      isAuthenticated: true,
      enabled: true,
    }));

    await waitFor(() => expect(result.current.topologyDataTruncated).toBe(true));
    expect(result.current.topologyTruncationInfo).toEqual({
      linksTruncated: true,
      linksLimit: 20000,
      graphTruncated: false,
      graphLimit: null,
    });

    mode = 'graph';
    act(() => result.current.setTopologySiteFilter('site-1'));
    await waitFor(() => expect(result.current.topologyTruncationInfo).toEqual({
      linksTruncated: false,
      linksLimit: null,
      graphTruncated: true,
      graphLimit: 5000,
    }));
    expect(result.current.topologyDataTruncated).toBe(true);

    mode = 'clean';
    await act(async () => { await result.current.handleRefreshTopologyData(); });
    expect(result.current.topologyDataTruncated).toBe(false);
    expect(result.current.topologyTruncationInfo).toBeNull();
  });

  it('stops discovery polling on disable/logout, forces device refresh on completion, and paginates >500 devices with dedup and error recovery', async () => {
    const refreshDevices = vi.fn().mockResolvedValue(undefined);
    const showToast = vi.fn();
    let pollCount = 0;
    let failSecondPage = true;

    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/topology/discover') {
        return response({ run_id: 'run-501', device_count: 750 });
      }
      if (url.includes('/api/topology/discovery-runs/run-501')) {
        if (url.includes('device_offset=2')) {
          if (failSecondPage) {
            return { ok: false, status: 500, json: async () => ({ detail: 'db busy' }) } as unknown as Response;
          }
          return response({
            run: {
              id: 'run-501',
              status: 'partial',
              total_devices: 750,
              processed_devices: 750,
              success_devices: 200,
              partial_devices: 300,
              failed_devices: 250,
              running_devices: 0,
              pending_devices: 0,
              progress_percent: 100,
            },
            devices: [
              { device_id: 'dev-dup', status: 'failed', error_code: 'timeout' },
              { device_id: 'dev-501', status: 'partial', error_code: 'snmp_protocol_fallback' },
            ],
            device_pagination: { limit: 500, offset: 2, total: 4, has_more: false },
          });
        }
        pollCount += 1;
        return response({
          run: {
            id: 'run-501',
            status: 'partial',
            total_devices: 750,
            processed_devices: 750,
            success_devices: 200,
            partial_devices: 300,
            failed_devices: 250,
            running_devices: 0,
            pending_devices: 0,
            progress_percent: 100,
          },
          devices: [
            { device_id: 'dev-1', status: 'failed', error_code: 'auth_failed' },
            { device_id: 'dev-dup', status: 'failed', error_code: 'timeout' },
          ],
          device_pagination: { limit: 500, offset: 0, total: 4, has_more: true },
        });
      }
      if (url.includes('/api/topology/links?')) return response({ links: [] });
      if (url === '/api/topology/sites') return response({ items: [] });
      return response({ data: [] });
    });

    const { result, rerender } = renderHook(
      ({ enabled }) => useTopology({
        devices: [],
        language: 'en',
        showToast,
        isAuthenticated: enabled,
        enabled,
        refreshDevices,
      }),
      { initialProps: { enabled: true } },
    );

    await act(async () => { await result.current.handleTriggerDiscovery(); });
    await waitFor(() => expect(result.current.topologyDiscoveryProgress?.status).toBe('partial'));
    expect(pollCount).toBe(1);
    expect(refreshDevices).toHaveBeenCalledWith('all', { force: true });
    expect(result.current.topologyDiscoveryHasMoreDevices).toBe(true);
    expect(result.current.topologyDiscoveryDevices).toHaveLength(2);

    // First attempt to load page 2 fails cleanly without losing page 1 or pagination state
    let loaded = true;
    await act(async () => { loaded = await result.current.loadMoreTopologyDiscoveryDevices(); });
    expect(loaded).toBe(false);
    expect(result.current.topologyDiscoveryLoadMoreError).toBe('db busy');
    expect(result.current.topologyDiscoveryDevices).toHaveLength(2);
    expect(result.current.topologyDiscoveryHasMoreDevices).toBe(true);

    // Retry page 2 succeeds and deduplicates dev-dup across pages
    failSecondPage = false;
    await act(async () => { loaded = await result.current.loadMoreTopologyDiscoveryDevices(); });
    expect(loaded).toBe(true);
    expect(result.current.topologyDiscoveryLoadMoreError).toBe('');
    expect(result.current.topologyDiscoveryHasMoreDevices).toBe(false);
    expect(result.current.topologyDiscoveryDevices.map((d) => d.device_id)).toEqual(['dev-1', 'dev-dup', 'dev-501']);

    // Disabling clears discovery state cleanly
    rerender({ enabled: false });
    await waitFor(() => expect(result.current.topologyDiscoveryProgress).toBeNull());
    expect(result.current.topologyDiscoveryDevices).toEqual([]);
    expect(result.current.topologyDiscoveryDevicePagination).toBeNull();
  });

  it('aborts in-flight discovery polling immediately when enabled becomes false', async () => {
    let pollSignal: AbortSignal | undefined;
    let pollCalls = 0;
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const url = String(input);
      if (url === '/api/topology/discover') return response({ run_id: 'run-live', device_count: 10 });
      if (url.includes('/api/topology/discovery-runs/run-live')) {
        pollCalls += 1;
        pollSignal = init?.signal ?? undefined;
        return new Promise<Response>(() => {});
      }
      if (url.includes('/api/topology/links?')) return response({ links: [] });
      if (url === '/api/topology/sites') return response({ items: [] });
      return response({ data: [] });
    });

    const { result, rerender } = renderHook(
      ({ enabled }) => useTopology({
        devices: [],
        language: 'en',
        showToast: vi.fn(),
        isAuthenticated: enabled,
        enabled,
      }),
      { initialProps: { enabled: true } },
    );

    await act(async () => { await result.current.handleTriggerDiscovery(); });
    await waitFor(() => expect(pollCalls).toBe(1));
    expect(pollSignal?.aborted).toBe(false);

    // Changing site filter while discovery is running must NOT abort or restart the active poll
    act(() => { result.current.setTopologySiteFilter('site-other'); });
    expect(pollSignal?.aborted).toBe(false);
    expect(pollCalls).toBe(1);

    rerender({ enabled: false });
    await waitFor(() => expect(pollSignal?.aborted).toBe(true));
    expect(result.current.topologyDiscoveryRunning).toBe(false);
    expect(result.current.topologyDiscoveryProgress).toBeNull();
  });

  it('preserves paginated >500 discovery devices across subsequent running poll ticks', async () => {
    vi.useFakeTimers();
    let pollTick = 0;
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/topology/discover') return response({ run_id: 'run-paged', device_count: 6 });
      if (url.includes('/api/topology/discovery-runs/run-paged')) {
        if (url.includes('device_offset=2')) {
          return response({
            run: { id: 'run-paged', status: 'running', total_devices: 6, processed_devices: 4, success_devices: 1, failed_devices: 3, running_devices: 2, pending_devices: 0, progress_percent: 66 },
            devices: [
              { device_id: 'dev-3', status: 'failed', error_code: 'timeout' },
              { device_id: 'dev-4', status: 'failed', error_code: 'timeout' },
            ],
            device_pagination: { limit: 2, offset: 2, total: 6, has_more: true },
          });
        }
        pollTick += 1;
        return response({
          run: { id: 'run-paged', status: 'running', total_devices: 6, processed_devices: pollTick * 2, success_devices: 1, failed_devices: 2, running_devices: 2, pending_devices: 0, progress_percent: 50 },
          devices: [
            { device_id: 'dev-1', status: 'failed', error_code: 'auth_failed' },
            { device_id: 'dev-2', status: 'partial', error_code: 'snmp_protocol_fallback' },
          ],
          device_pagination: { limit: 2, offset: 0, total: 6, has_more: true },
        });
      }
      if (url.includes('/api/topology/links?')) return response({ links: [] });
      if (url === '/api/topology/sites') return response({ items: [] });
      return response({ data: [] });
    });

    const { result } = renderHook(() => useTopology({
      devices: [],
      language: 'en',
      showToast: vi.fn(),
      isAuthenticated: true,
      enabled: true,
    }));

    await act(async () => { await result.current.handleTriggerDiscovery(); });
    await act(async () => { await Promise.resolve(); await Promise.resolve(); });
    expect(pollTick).toBe(1);
    expect(result.current.topologyDiscoveryDevices.map((d) => d.device_id)).toEqual(['dev-1', 'dev-2']);

    await act(async () => { await result.current.loadMoreTopologyDiscoveryDevices(); });
    expect(result.current.topologyDiscoveryDevices.map((d) => d.device_id)).toEqual(['dev-1', 'dev-2', 'dev-3', 'dev-4']);

    // Next 1.5s poll tick must keep dev-3 & dev-4 instead of wiping them back to page 0
    await act(async () => { await vi.advanceTimersByTimeAsync(1500); });
    expect(pollTick).toBe(2);
    expect(result.current.topologyDiscoveryDevices.map((d) => d.device_id)).toEqual(['dev-1', 'dev-2', 'dev-3', 'dev-4']);
    expect(result.current.topologyDiscoveryHasMoreDevices).toBe(true);
    vi.useRealTimers();
  });

  it('preserves null link selection on node click and syncs selection against post-hideOrphanDevices list', async () => {
    const devA = { id: 'dev-a', hostname: 'core-a', status: 'online', role: 'core', site_id: 's1' } as Device;
    const devB = { id: 'dev-b', hostname: 'acc-b', status: 'online', role: 'access', site_id: 's1' } as Device;
    const devOrphan = { id: 'dev-orphan', hostname: 'orphan-1', status: 'online', role: 'access', site_id: 's1' } as Device;

    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url.includes('/api/topology/links?')) {
        return response({
          links: [{ id: 'link-ab', link_key: 'link-ab', source_device_id: 'dev-a', target_device_id: 'dev-b' }],
        });
      }
      if (url === '/api/topology/sites') return response({ items: [] });
      return response({ data: [] });
    });

    const { result } = renderHook(() => useTopology({
      devices: [devA, devB, devOrphan],
      language: 'en',
      showToast: vi.fn(),
      isAuthenticated: true,
      enabled: true,
    }));

    await waitFor(() => expect(result.current.topologyVisibleLinks).toHaveLength(1));

    // Clicking a node sets device id and link null -> selection sync must NOT auto-select topologyDeviceLinks[0]
    act(() => {
      result.current.setSelectedTopologyDeviceId('dev-a');
      result.current.setSelectedTopologyLinkKey(null);
    });
    expect(result.current.selectedTopologyDeviceId).toBe('dev-a');
    expect(result.current.selectedTopologyLinkKey).toBeNull();

    // Selecting an orphan device and then enabling hideOrphanDevices clears selection
    act(() => { result.current.setSelectedTopologyDeviceId('dev-orphan'); });
    expect(result.current.selectedTopologyDeviceId).toBe('dev-orphan');
    act(() => { result.current.setHideOrphanDevices(true); });
    await waitFor(() => expect(result.current.selectedTopologyDeviceId).toBeNull());
  });

  it('deduplicates concurrent /api/topology/icons requests in grouped mode and clears icon/query caches on auth change', async () => {
    let iconCatalogCalls = 0;
    vi.mocked(fetch).mockImplementation(async (input) => {
      const url = String(input);
      if (url === '/api/topology/icons') {
        iconCatalogCalls += 1;
        return response({ icons: [], type_defaults: {}, device_overrides: {}, can_manage: false });
      }
      if (url.includes('/api/topology/links?')) return response({ links: [] });
      if (url === '/api/topology/sites') return response({ items: [] });
      return response({ data: [] });
    });

    const devices = [{ id: 'd1', role: 'core' }] as Device[];
    const h1 = renderHook(() => useTopologyIcons(devices, true));
    const h2 = renderHook(() => useTopologyIcons(devices, true));
    await waitFor(() => expect(h1.result.current.catalog).not.toBeNull());
    await waitFor(() => expect(h2.result.current.catalog).not.toBeNull());
    expect(iconCatalogCalls).toBe(1);

    // Populate queryCache and verify disabling/revoking useTopology clears both queryCache and icon cache
    setApiQueryData(['topology-generation-status', 'default'], { health: 'healthy' });
    const topo = renderHook(
      ({ enabled }) => useTopology({ devices: [], language: 'en', showToast: vi.fn(), isAuthenticated: enabled, enabled }),
      { initialProps: { enabled: true } },
    );
    await waitFor(() => expect(fetch).toHaveBeenCalledWith('/api/topology/sites', expect.anything()));
    topo.rerender({ enabled: false });

    const queryProbe = renderHook(() => useApiQuery(['topology-generation-status', 'default'], { enabled: false }));
    expect(queryProbe.result.current.data).toBeUndefined();

    // Next icon hook mount fetches fresh catalog because icon cache was cleared
    const h3 = renderHook(() => useTopologyIcons(devices, true));
    await waitFor(() => expect(iconCatalogCalls).toBe(2));
    expect(h3.result.current.catalog).not.toBeNull();
  });

  it('handles map export cleanly in overview mode and excludes grid background on 10k-scale SVG export', async () => {
    const showToast = vi.fn();
    const { result } = renderHook(() => useTopology({
      devices: [],
      language: 'zh',
      showToast,
      isAuthenticated: true,
      enabled: true,
    }));

    // Overview mode (no svg mounted): fails cleanly with localized Chinese toast
    const container = document.createElement('div');
    Object.defineProperty(result.current.topologyRef, 'current', { value: container, configurable: true });
    await act(async () => { await result.current.handleExportMap(); });
    expect(showToast).toHaveBeenCalledWith(expect.stringContaining('进入站点拓扑视图'), 'error');

    // Site / Uplink-Groups mode with opacity-0 wrapper, grid background, and 10k-scale world bounds
    showToast.mockClear();
    const hiddenWrapper = document.createElement('div');
    hiddenWrapper.className = 'opacity-0';
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    svg.setAttribute('class', 'topology-graph-svg');
    svg.setAttribute('width', '1200');
    svg.setAttribute('height', '800');
    const cleanupSpy = vi.fn();
    (svg as SVGSVGElement & { __injectTopologyExportEdges?: () => () => void }).__injectTopologyExportEdges = () => cleanupSpy;
    const world = document.createElementNS('http://www.w3.org/2000/svg', 'g');
    world.setAttribute('class', 'topology-world');
    const grid = document.createElementNS('http://www.w3.org/2000/svg', 'rect');
    grid.setAttribute('class', 'topology-grid-background');
    Object.defineProperty(grid, 'getBBox', { value: () => ({ x: -100_000, y: -100_000, width: 200_000, height: 200_000 }) });
    const nodesLayer = document.createElementNS('http://www.w3.org/2000/svg', 'g');
    Object.defineProperty(nodesLayer, 'getBBox', { value: () => ({ x: 0, y: 0, width: 50_000, height: 40_000 }) });
    world.appendChild(grid);
    world.appendChild(nodesLayer);
    svg.appendChild(world);
    hiddenWrapper.appendChild(svg);
    container.appendChild(hiddenWrapper);

    let capturedBlobSvg = '';
    vi.spyOn(URL, 'createObjectURL').mockImplementation((blob: Blob | MediaSource) => {
      if (blob instanceof Blob) {
        void blob.text().then((txt) => { capturedBlobSvg = txt; });
      }
      return 'blob:export-test';
    });
    const revokeSpy = vi.spyOn(URL, 'revokeObjectURL').mockImplementation(() => {});
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    let drawnWidth = 0;
    let drawnHeight = 0;
    let createdCanvas: HTMLCanvasElement | null = null;
    const origCreateElement = document.createElement.bind(document);
    vi.spyOn(document, 'createElement').mockImplementation(((tagName: string) => {
      const el = origCreateElement(tagName);
      if (tagName.toLowerCase() === 'canvas') {
        const canvas = el as HTMLCanvasElement;
        createdCanvas = canvas;
        vi.spyOn(canvas, 'getContext').mockReturnValue({
          fillStyle: '',
          fillRect: vi.fn(),
          drawImage: vi.fn((_img: unknown, _x: number, _y: number, w: number, h: number) => {
            drawnWidth = w;
            drawnHeight = h;
          }),
        } as unknown as CanvasRenderingContext2D);
        vi.spyOn(canvas, 'toDataURL').mockReturnValue('data:image/png;base64,BBBB');
      }
      return el;
    }) as typeof document.createElement);
    class MockImage {
      onload: (() => void) | null = null;
      onerror: (() => void) | null = null;
      set src(_value: string) { queueMicrotask(() => this.onload?.()); }
    }
    vi.stubGlobal('Image', MockImage);

    await act(async () => { await result.current.handleExportMap(); });
    expect(cleanupSpy).toHaveBeenCalledTimes(1);
    expect(clickSpy).toHaveBeenCalledTimes(1);
    expect(drawnWidth).toBeGreaterThan(0);
    expect(drawnWidth).toBeLessThanOrEqual(32_767);
    expect(drawnHeight).toBeLessThanOrEqual(32_767);
    expect(drawnWidth * drawnHeight).toBeLessThanOrEqual(16_000_000);
    expect(createdCanvas?.width).toBe(0);
    expect(createdCanvas?.height).toBe(0);
    expect(revokeSpy).toHaveBeenCalledWith('blob:export-test');
    expect(showToast).toHaveBeenCalledWith('拓扑图导出成功', 'success');
    await waitFor(() => expect(capturedBlobSvg).toContain('未知'));

    // Load mode in Chinese renders localized labelZh ('无数据')
    svg.dataset.linkColorMode = 'load';
    capturedBlobSvg = '';
    await act(async () => { await result.current.handleExportMap(); });
    await waitFor(() => expect(capturedBlobSvg).toContain('无数据'));
  });

  it('deduplicates merged discovery devices by device_id preserving latest state', () => {
    const merged = mergeTopologyDiscoveryDevices(
      [{ device_id: 'd1', status: 'running' }, { device_id: 'd2', status: 'failed' }],
      [{ device_id: 'd1', status: 'partial', error_code: 'snmp_protocol_fallback' }, { device_id: 'd3', status: 'skipped' }],
    );
    expect(merged).toEqual([
      { device_id: 'd1', status: 'partial', error_code: 'snmp_protocol_fallback' },
      { device_id: 'd2', status: 'failed' },
      { device_id: 'd3', status: 'skipped' },
    ]);
  });
});

