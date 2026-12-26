import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { MemoryRouter } from 'react-router-dom';
import IPLocatorPage from './IPLocatorPage';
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
});

