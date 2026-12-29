import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import IPLocatorPage from './IPLocatorPage';
import { DevicePanoramaPanel } from '../components/ipam/DevicePanoramaPanel';
import { locateIpWithRun } from '../utils/ipLocatorRuns';

vi.mock('../utils/ipLocatorRuns', () => ({ locateIpWithRun: vi.fn() }));

const renderLocator = (mode?: 'diagnose-only' | 'nsot-only' | 'toolbox') => render(
  <MemoryRouter initialEntries={['/ipam/locate']}> <IPLocatorPage language="en" t={(key) => key} mode={mode} /> </MemoryRouter>,
);

describe('IPLocatorPage search controls', () => {
  beforeEach(() => {
    localStorage.setItem('netops_token', 'test-token');
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue({ ok: true, json: async () => ({ items: [] }), }));
    vi.mocked(locateIpWithRun).mockResolvedValue({
      target_ip: '198.51.100.25',
      found: false,
      mac: null,
      mac_display: null,
      arp_source: null,
      locations: [],
      searched_devices: { arp: [], mac: [], lldp: [] },
      timestamp: '2026-10-21T00:00:00Z',
      errors: [],
    });
  });
  afterEach(() => { cleanup(); localStorage.removeItem('netops_token'); vi.unstubAllGlobals(); });
  it('labels the IP field and submits a lookup from the visible action', async () => {
    renderLocator();
    const ipInput = screen.getByRole('textbox', { name: 'IP or MAC address' });
    const locateButton = screen.getByRole('button', { name: 'Locate' });
    expect((locateButton as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(ipInput, { target: { value: '198.51.100.25' } });
    expect((locateButton as HTMLButtonElement).disabled).toBe(false);
    fireEvent.click(locateButton);
    await waitFor(() => expect(locateIpWithRun).toHaveBeenCalledWith(expect.objectContaining({ ip: '198.51.100.25', token: 'test-token', })));
    expect(await screen.findByText('IP access port unconfirmed')).toBeTruthy();
  });
  it('distinguishes an ARP hit with an unconfirmed access port from a missing IP', async () => {
    vi.mocked(locateIpWithRun).mockResolvedValue({
      target_ip: '172.16.10.100',
      found: false,
      mac: '1ac2-e797-1006',
      mac_display: '1ac2-e797-1006',
      arp_source: {device_id: 'core', device: 's6850_18', interface: 'Vlan-interface10', vlan: '10',},
      locations: [],
      searched_devices: { arp: ['s6850_18'], mac: ['s6850_18', 's6850_19', 's6850_20'], lldp: [] },
      timestamp: '2026-12-05T15:06:53+08:00',
      errors: ['s6850_20 MAC table did not contain the target MAC'],
      historical_last_seen: {
        status: 'offline_historical_snapshot',
        ip: '172.16.10.100',
        mac: '1ac2-e797-1006',
        device_id: 'edge',
        device: 's6850_20',
        port: 'GE1/0/2',
        vlan: '10',
        last_seen: '2026-12-05T14:19:48+08:00',
        source: 'locator_observations',
      },
    });
    renderLocator();
    const ipInput = screen.getByRole('textbox', { name: 'IP or MAC address' });
    fireEvent.change(ipInput, { target: { value: '172.16.10.100' } });
    fireEvent.click(screen.getByRole('button', { name: 'Locate' }));
    expect(await screen.findByText('Current access port unconfirmed')).toBeTruthy();
    expect(screen.getByText('Last observed location (not confirmed current)')).toBeTruthy();
    expect(screen.getByText('s6850_20 : GE1/0/2 (VLAN 10) · MAC 1ac2-e797-1006')).toBeTruthy();
    expect(screen.queryByText('IP Address Not Found')).toBeNull();
  });
  it('ignores a second form submission while a lookup is still loading', async () => {
    let finishLookup: ((value: Awaited<ReturnType<typeof locateIpWithRun>>) => void) | undefined;
    vi.mocked(locateIpWithRun).mockImplementation(() => new Promise((resolve) => { finishLookup = resolve; }));
    renderLocator();
    const ipInput = screen.getByRole('textbox', { name: 'IP or MAC address' });
    fireEvent.change(ipInput, { target: { value: '198.51.100.25' } });
    const searchForm = ipInput.closest('form');
    expect(searchForm).not.toBeNull();
    fireEvent.submit(searchForm as HTMLFormElement);
    await waitFor(() => expect(locateIpWithRun).toHaveBeenCalledTimes(1));
    fireEvent.submit(searchForm as HTMLFormElement);
    expect(locateIpWithRun).toHaveBeenCalledTimes(1);
    finishLookup?.({
      target_ip: '198.51.100.25',
      found: false,
      mac: null,
      mac_display: null,
      arp_source: null,
      locations: [],
      searched_devices: { arp: [], mac: [], lldp: [] },
      timestamp: '2026-10-21T00:00:00Z',
      errors: [],
    });
    expect(await screen.findByText('IP access port unconfirmed')).toBeTruthy();
  });
  it('exposes the selected tool view to assistive technology', () => {
    renderLocator();
    expect(screen.getByRole('group', { name: 'IP locator views' })).toBeTruthy();
    const locateTab = screen.getByRole('button', { name: 'IP Locate' });
    const probeTab = screen.getByRole('button', { name: 'Connectivity Probe' });
    expect(locateTab.getAttribute('aria-pressed')).toBe('true');
    fireEvent.click(probeTab);
    expect(probeTab.getAttribute('aria-pressed')).toBe('true');
    expect(locateTab.getAttribute('aria-pressed')).toBe('false');
  });
  it('keeps the retired NSOT collection policy entry unavailable', async () => {
    renderLocator('nsot-only');
    await waitFor(() => expect(fetch).toHaveBeenCalled());
    expect(screen.queryByRole('button', { name: 'Collection Templates' })).toBeNull();
    expect(screen.queryByRole('dialog', { name: 'NSOT Device Collection Templates' })).toBeNull();
    const calls = vi.mocked(fetch).mock.calls.map(([url]) => String(url));
    expect(calls.some((url) => url.includes('/api/collection-plans/'))).toBe(false);
  });

  it('stops auto-retrying NSOT fetches after an HTTP 403 error', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: RequestInfo | URL) => {
      const target = String(url);
      if (target.includes('/api/ip-locator/')) {
        return {
          ok: false,
          status: 403,
          json: async () => ({ detail: { message: "Current license does not include module 'ipam'" } }),
        };
      }
      return { ok: true, status: 200, json: async () => ({ items: [] }) };
    }));
    renderLocator('nsot-only');
    expect(await screen.findByText(/403/)).toBeTruthy();
    await new Promise((r) => setTimeout(r, 80));
    const nsotCalls = vi.mocked(fetch).mock.calls
      .map(([url]) => String(url))
      .filter((url) => url.includes('/api/ip-locator/network-endpoints'));
    expect(nsotCalls).toHaveLength(1);
  });

  it('preserves ARP sweep failure error after fallback ARP table refresh succeeds', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: RequestInfo | URL) => {
      const target = String(url);
      if (target.includes('/api/ip-locator/arp-sweep')) {
        return { ok: false, status: 500, json: async () => ({ detail: 'ARP sweep failed on core' }) };
      }
      if (target.includes('/api/ip-locator/arp-table')) {
        return { ok: true, status: 200, json: async () => ({ total: 0, ttl_seconds: 300, sweep_interval_seconds: 600, entries: [], timestamp: '2026-12-27T00:00:00Z' }) };
      }
      return { ok: true, status: 200, json: async () => ({ items: [] }) };
    }));
    renderLocator();
    fireEvent.click(screen.getByRole('button', { name: 'ARP Table' }));
    const sweepBtn = await screen.findByRole('button', { name: 'Sweep Now' });
    await waitFor(() => expect((sweepBtn as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(sweepBtn);
    expect(await screen.findByText('ARP sweep failed on core')).toBeTruthy();
  });

  it.each(['0', '80abc', '65536', '1.5', ''])('rejects invalid NPA port %s before submitting', (value) => {
    render(<MemoryRouter initialEntries={['/assets/diagnose?source=192.0.2.1&destination=192.0.2.2&vrf=QA']}>
      <IPLocatorPage language="en" t={k => k} mode="diagnose-only" />
    </MemoryRouter>);
    expect(screen.getByDisplayValue('192.0.2.1')).toBeTruthy();
    expect(screen.getByDisplayValue('192.0.2.2')).toBeTruthy();
    expect(screen.getByDisplayValue('QA')).toBeTruthy();
    fireEvent.change(screen.getByPlaceholderText('443'), { target: { value } });
    fireEvent.click(screen.getByRole('button', { name: 'Start Diagnose' }));
    expect(screen.getByText(/Enter an integer port/)).toBeTruthy();
    expect(vi.mocked(fetch).mock.calls.some(([url]) => String(url).endsWith('/diagnose'))).toBe(false);
  });

  it('keeps conflicts and device evidence, never reads shared history or creates a fake success', async () => {
    localStorage.setItem('nexora_npa_history', JSON.stringify([{ source_ip: 'other-account' }]));
    vi.stubGlobal('fetch', vi.fn(async (url) => ({ ok: true, json: async () => String(url).endsWith('/diagnose') ? {
      source_ip: '192.0.2.1', target_ip: '192.0.2.2', protocol: 'TCP', port: 443, hops: [],
      steps: [{ name: 'P8. TCP', status: 'failed', message: 'timeout' }],
      report: { conclusion: 'unknown', diagnostic_status: 'evidence_conflict', reason: 'Interface evidence retained' },
    } : { items: [] } })));
    renderLocator('diagnose-only');
    expect(localStorage.getItem('nexora_npa_history')).toBeNull();
    fireEvent.change(screen.getByPlaceholderText('e.g. 10.1.1.10'), { target: { value: '192.0.2.1' } });
    fireEvent.change(screen.getByPlaceholderText('e.g. 172.16.1.100'), { target: { value: '192.0.2.2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Start Diagnose' }));
    expect(await screen.findByText('Interface evidence retained')).toBeTruthy();
    expect(screen.getAllByText('Evidence Conflict'.toLowerCase(), { exact: false }).length).toBeGreaterThan(0);
    expect(screen.queryByText('End-to-end connectivity is normal')).toBeNull();
    expect(localStorage.getItem('nexora_npa_history')).toBeNull();
  });

  it('aborts diagnose request and clears polling timer on unmount', async () => {
    let diagSignal: AbortSignal | undefined;
    vi.stubGlobal('fetch', vi.fn().mockImplementation((url: RequestInfo | URL, init?: RequestInit) => {
      if (String(url).includes('/api/ip-locator/diagnose')) {
        diagSignal = init?.signal as AbortSignal | undefined;
        return new Promise(() => {});
      }
      return Promise.resolve({ ok: true, status: 200, json: async () => ({ items: [] }) });
    }));
    const { unmount } = renderLocator('diagnose-only');
    fireEvent.change(screen.getByPlaceholderText('e.g. 10.1.1.10'), { target: { value: '10.0.0.1' } });
    fireEvent.change(screen.getByPlaceholderText('e.g. 172.16.1.100'), { target: { value: '10.0.0.2' } });
    fireEvent.click(screen.getByRole('button', { name: 'Start Diagnose' }));
    await waitFor(() => expect(diagSignal).toBeDefined());
    expect(diagSignal?.aborted).toBe(false);
    unmount();
    expect(diagSignal?.aborted).toBe(true);
  });

  it('debounces DevicePanoramaPanel search and resets page without double-fetching on device switch', async () => {
    const makePanorama = (id: string) => ({
      asset_identity: { device_id: id, entity_uid: id, hostname: `sw-${id}`, canonical_mgmt_ip: '10.0.0.1', status: 'online', role: 'access', vendor: 'h3c', platform: 'comware', model: 's6850', os_version: '7.1', serial_number: 'sn', vsys_id: 'default', ha_cluster_id: '', ha_role: 'STANDALONE', base_mac: 'aabbccddeeff', uptime: '1d', site_id: 's1', physical_location: '' },
      l3_interfaces: [],
      target_port_diagnostics: null,
      arp_mac_preview: { arp: [], arp_total: 25, arp_page: 1, arp_page_size: 10, arp_total_pages: 3, mac: [], mac_total: 0, mac_page: 1, mac_page_size: 10, mac_total_pages: 1, limit: 10 },
      topology_neighbors: [],
    });
    const fetchMock = vi.fn().mockImplementation(async (url: RequestInfo | URL) => {
      const id = String(url).includes('/dev2') ? 'dev2' : 'dev1';
      return { ok: true, status: 200, json: async () => makePanorama(id) };
    });
    vi.stubGlobal('fetch', fetchMock);
    const { rerender } = render(<DevicePanoramaPanel deviceId="dev1" zh={false} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(1));
    fireEvent.click(screen.getByRole('button', { name: /ARP & MAC/ }));
    fireEvent.click(screen.getByRole('button', { name: 'Next' }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(2));
    expect(String(fetchMock.mock.calls[1][0])).toContain('arp_page=2');

    // Rapid typing should debounce into a single fetch at page 1.
    const searchInput = screen.getByPlaceholderText('Search IP / MAC / Interface / VLAN...');
    fireEvent.change(searchInput, { target: { value: '10.' } });
    fireEvent.change(searchInput, { target: { value: '10.0.' } });
    expect(fetchMock).toHaveBeenCalledTimes(2);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(3));
    expect(String(fetchMock.mock.calls[2][0])).toContain('q=10.0.');
    expect(String(fetchMock.mock.calls[2][0])).toContain('arp_page=1');

    // Switching deviceId should fire once with arp_page=1 and abort cleanly if superseded.
    rerender(<DevicePanoramaPanel deviceId="dev2" zh={false} />);
    await waitFor(() => expect(fetchMock).toHaveBeenCalledTimes(4));
    expect(String(fetchMock.mock.calls[3][0])).toContain('/dev2?');
    expect(String(fetchMock.mock.calls[3][0])).toContain('arp_page=1');
    expect((fetchMock.mock.calls[3][1] as RequestInit)?.signal).toBeInstanceOf(AbortSignal);
  });
});

