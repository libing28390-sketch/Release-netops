import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import TopologyPathPanel, {
  type TopologyPathHighlight,
  type TopologyPathVerifyResponse,
} from './TopologyPathPanel';

const makeVerifiedResponse = (): TopologyPathVerifyResponse => ({
  mode: 'snapshot_only',
  direction: 'forward',
  auto_mirrored_reverse: false,
  source: '10.10.1.10',
  destination: '10.20.1.20',
  requested_vrf: 'vrf-corp',
  resolved_vrf: 'vrf-corp',
  address_family: 'ipv4',
  time_window_minutes: 30,
  status: 'verified',
  complete: true,
  stop_reason: null,
  path_type: 'cross_subnet_l3',
  boundaries: [
    {
      code: 'cross_subnet_l3',
      severity: 'info',
      layer: 'forwarding_path',
      vrf: 'vrf-corp',
      detail: 'Verified cross-subnet L3 path across 2 hop(s).',
    },
  ],
  endpoint_location: {
    layer: 'endpoint_location',
    source: {
      query: '10.10.1.10',
      ip: '10.10.1.10',
      resolved: true,
      device_id: 'r1',
      hostname: 'edge-r1',
      interface: 'Vlan10',
      mac: '00:11:22:33:44:10',
      vlan: 10,
      vrf: 'vrf-corp',
      observed_at: '2026-12-29T09:58:00+00:00',
    },
    destination: {
      query: '10.20.1.20',
      ip: '10.20.1.20',
      resolved: true,
      device_id: 'r2',
      hostname: 'core-r2',
      interface: 'Vlan20',
      mac: '00:11:22:33:44:20',
      vlan: 20,
      vrf: 'vrf-corp',
      observed_at: '2026-12-29T09:58:00+00:00',
    },
  },
  physical_adjacency: {
    layer: 'physical_only',
    is_forwarding_path: false,
    disclaimer: 'Physical adjacency only; not a verified forwarding path.',
    adjacencies: [
      {
        link_key: 'lk-r1-r2',
        source_device_id: 'r1',
        source_hostname: 'edge-r1',
        source_port: 'Gi0/1',
        target_device_id: 'r2',
        target_hostname: 'core-r2',
        target_port: 'Gi0/1',
        link_kind: 'physical',
        discovery_source: 'lldp',
        observed_at: '2026-12-29T09:58:00+00:00',
      },
    ],
  },
  forwarding_path: {
    layer: 'forwarding_path',
    verified: true,
    path_type: 'cross_subnet_l3',
    hops: [
      {
        hop_index: 1,
        device_id: 'r1',
        hostname: 'edge-r1',
        in_interface: 'Vlan10',
        out_interface: 'Gi0/1',
        next_hop: '172.16.0.2',
        vrf: 'vrf-corp',
        evidence_type: 'l3_route_ipv4',
        observed_at: '2026-12-29T09:58:00+00:00',
        aggregate_group: null,
        ecmp_branches: [],
        edge_key: 'lk-r1-r2',
      },
      {
        hop_index: 2,
        device_id: 'r2',
        hostname: 'core-r2',
        in_interface: 'Gi0/1',
        out_interface: 'Vlan20',
        next_hop: '10.20.1.20',
        vrf: 'vrf-corp',
        evidence_type: 'l3_connected_arp',
        observed_at: '2026-12-29T09:58:00+00:00',
        aggregate_group: null,
        ecmp_branches: [],
        edge_key: null,
      },
    ],
  },
  highlight: {
    hopDeviceIds: ['r1', 'r2'],
    hopEdgeKeys: ['lk-r1-r2'],
    complete: true,
    stopReason: null,
  },
});

describe('TopologyPathPanel (TOPO-PR08)', () => {
  beforeEach(() => {
    localStorage.clear();
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('calls POST /api/topology/path-verify, renders all 3 layers, emits pathHighlight, and clears on close', async () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => makeVerifiedResponse(),
    } as Response);
    const onHighlightChange = vi.fn<(h: TopologyPathHighlight | null) => void>();
    const onClose = vi.fn();

    render(
      <TopologyPathPanel
        language="en"
        hasIpamModule={false}
        onHighlightChange={onHighlightChange}
        onClose={onClose}
      />,
    );

    // Under topology-only license (hasIpamModule=false), IP Locator handoff is hidden
    expect(screen.queryByTestId('path-open-ip-locator')).toBeNull();
    expect(screen.getByTestId('path-topology-only-notice')).toBeTruthy();

    fireEvent.change(screen.getByLabelText('Source'), { target: { value: '10.10.1.10' } });
    fireEvent.change(screen.getByLabelText('Destination'), { target: { value: '10.20.1.20' } });
    fireEvent.change(screen.getByLabelText('VRF'), { target: { value: 'vrf-corp' } });
    fireEvent.change(screen.getByLabelText('Time window (minutes)'), { target: { value: '30' } });
    fireEvent.click(screen.getByRole('button', { name: /Verify Snapshot Path/i }));

    await waitFor(() => {
      expect(screen.getByTestId('path-layer-endpoint')).toBeTruthy();
      expect(screen.getByTestId('path-layer-forwarding')).toBeTruthy();
      expect(screen.getByTestId('path-layer-physical')).toBeTruthy();
    });

    // Strictly calls /api/topology/path-verify and ZERO calls to /api/ip-locator
    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0];
    expect(url).toBe('/api/topology/path-verify');
    expect(init?.method).toBe('POST');
    expect(JSON.parse(String(init?.body))).toEqual({
      source: '10.10.1.10',
      destination: '10.20.1.20',
      address_family: 'auto',
      vrf: 'vrf-corp',
      time_window_minutes: 30,
    });
    expect(fetchSpy.mock.calls.some(([u]) => String(u).includes('/api/ip-locator'))).toBe(false);

    // Highlight emitted matching TopologyGraph pathHighlight contract
    expect(onHighlightChange).toHaveBeenCalledWith({
      hopDeviceIds: ['r1', 'r2'],
      hopEdgeKeys: ['lk-r1-r2'],
      complete: true,
      stopReason: null,
    });

    // Closing clears highlight and calls onClose
    fireEvent.click(screen.getByLabelText('Close path panel'));
    expect(onHighlightChange).toHaveBeenLastCalledWith(null);
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it('aborts in-flight request on Cancel with ZERO stale writeback even if promise resolves later', async () => {
    let resolveFetch!: (val: Response) => void;
    let capturedSignal: AbortSignal | undefined;
    vi.spyOn(globalThis, 'fetch').mockImplementation((_url, init) => {
      capturedSignal = init?.signal ?? undefined;
      return new Promise<Response>((resolve) => {
        resolveFetch = resolve;
      });
    });

    const onHighlightChange = vi.fn();
    render(
      <TopologyPathPanel
        language="en"
        hasIpamModule={false}
        initialSource="10.10.1.10"
        initialDestination="10.20.1.20"
        onHighlightChange={onHighlightChange}
        onClose={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Verify Snapshot Path/i }));
    expect(capturedSignal?.aborted).toBe(false);

    // Click Cancel immediately
    fireEvent.click(screen.getByRole('button', { name: /Cancel/i }));
    expect(capturedSignal?.aborted).toBe(true);
    expect(screen.getByRole('status').textContent).toContain('cancelled');

    // Simulate a late response arriving AFTER cancellation
    resolveFetch({
      ok: true,
      status: 200,
      json: async () => makeVerifiedResponse(),
    } as Response);

    await new Promise((r) => setTimeout(r, 20));

    // ZERO stale writeback to UI or graph highlight!
    expect(screen.queryByTestId('path-layer-forwarding')).toBeNull();
    expect(onHighlightChange).not.toHaveBeenCalled();
  });

  it('allows explicit user-initiated IP Locator handoff ONLY when hasIpamModule=true and never auto-probes', () => {
    const fetchSpy = vi.spyOn(globalThis, 'fetch');
    const onOpenIpLocator = vi.fn();

    render(
      <TopologyPathPanel
        language="en"
        hasIpamModule={true}
        initialSource="10.10.1.10"
        initialDestination="10.20.1.20"
        onHighlightChange={vi.fn()}
        onClose={vi.fn()}
        onOpenIpLocator={onOpenIpLocator}
      />,
    );

    // Opening panel never auto-probes or calls /api/ip-locator
    expect(fetchSpy).not.toHaveBeenCalled();
    const handoffBtn = screen.getByTestId('path-open-ip-locator');
    fireEvent.click(handoffBtn);
    expect(onOpenIpLocator).toHaveBeenCalledWith({
      source: '10.10.1.10',
      destination: '10.20.1.20',
      vrf: undefined,
    });
    expect(fetchSpy).not.toHaveBeenCalled();
  });

  it('renders ECMP branches and stop reason clearly on partial results', async () => {
    const ecmpResponse: TopologyPathVerifyResponse = {
      ...makeVerifiedResponse(),
      status: 'partial',
      complete: false,
      stop_reason: 'ecmp_divergent',
      boundaries: [
        {
          code: 'ecmp_divergent',
          severity: 'warning',
          layer: 'forwarding_path',
          device_id: 'r1',
          hostname: 'edge-r1',
          detail: 'ECMP divergence on edge-r1: 2 equal-cost routes.',
        },
      ],
      forwarding_path: {
        layer: 'forwarding_path',
        verified: false,
        path_type: 'cross_subnet_l3',
        ecmp_divergent: true,
        hops: [
          {
            hop_index: 1,
            device_id: 'r1',
            hostname: 'edge-r1',
            in_interface: 'Vlan10',
            out_interface: 'Gi0/1',
            next_hop: null,
            vrf: 'default',
            evidence_type: 'l3_route_ecmp',
            observed_at: '2026-12-29T09:58:00+00:00',
            ecmp_branches: [
              { out_interface: 'Gi0/1', next_hostname: 'spine-1', next_hop: '172.16.1.2' },
              { out_interface: 'Gi0/2', next_hostname: 'spine-2', next_hop: '172.16.2.2' },
            ],
          },
        ],
      },
      highlight: {
        hopDeviceIds: ['r1'],
        hopEdgeKeys: [],
        complete: false,
        stopReason: 'ecmp_divergent',
      },
    };
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => ecmpResponse,
    } as Response);

    const onHighlightChange = vi.fn();
    render(
      <TopologyPathPanel
        language="en"
        hasIpamModule={false}
        initialSource="10.10.1.10"
        initialDestination="10.99.0.50"
        onHighlightChange={onHighlightChange}
        onClose={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Verify Snapshot Path/i }));
    await waitFor(() => {
      expect(screen.getByTestId('path-stop-reason').textContent).toContain('ECMP');
    });
    expect(screen.getByText(/spine-1/)).toBeTruthy();
    expect(screen.getByText(/spine-2/)).toBeTruthy();
    expect(onHighlightChange).toHaveBeenCalledWith({
      hopDeviceIds: ['r1'],
      hopEdgeKeys: [],
      complete: false,
      stopReason: 'ecmp_divergent',
    });
  });

  it('clears previous result and highlight on direction swap (no auto-mirroring) and on site change / unmount', async () => {
    vi.spyOn(globalThis, 'fetch').mockResolvedValue({
      ok: true,
      status: 200,
      json: async () => makeVerifiedResponse(),
    } as Response);
    const onHighlightChange = vi.fn();

    const { rerender, unmount } = render(
      <TopologyPathPanel
        language="en"
        hasIpamModule={false}
        initialSource="10.10.1.10"
        initialDestination="10.20.1.20"
        siteId="site-a"
        onHighlightChange={onHighlightChange}
        onClose={vi.fn()}
      />,
    );

    fireEvent.click(screen.getByRole('button', { name: /Verify Snapshot Path/i }));
    await waitFor(() => {
      expect(screen.getByTestId('path-layer-forwarding')).toBeTruthy();
    });

    // Swapping direction swaps inputs and clears previous forward result & highlight (never auto-mirrors)
    fireEvent.click(screen.getByLabelText('Swap source and destination'));
    expect((screen.getByLabelText('Source') as HTMLInputElement).value).toBe('10.20.1.20');
    expect((screen.getByLabelText('Destination') as HTMLInputElement).value).toBe('10.10.1.10');
    expect(screen.queryByTestId('path-layer-forwarding')).toBeNull();
    expect(onHighlightChange).toHaveBeenLastCalledWith(null);

    // Re-verify then change siteId -> clears highlight
    fireEvent.click(screen.getByRole('button', { name: /Verify Snapshot Path/i }));
    await waitFor(() => {
      expect(screen.getByTestId('path-layer-forwarding')).toBeTruthy();
    });
    rerender(
      <TopologyPathPanel
        language="en"
        hasIpamModule={false}
        initialSource="10.20.1.20"
        initialDestination="10.10.1.10"
        siteId="site-b"
        onHighlightChange={onHighlightChange}
        onClose={vi.fn()}
      />,
    );
    expect(onHighlightChange).toHaveBeenLastCalledWith(null);

    unmount();
    expect(onHighlightChange).toHaveBeenLastCalledWith(null);
  });
});
