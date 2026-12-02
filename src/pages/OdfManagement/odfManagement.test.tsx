import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import OdfManagementTab from './index';
import {
  OdfApiError,
  OdfFrameSummary,
  OdfPortRecord,
  aggregateFramesStats,
  buildOdfResourceTree,
  classifyPortThreeDimState,
  extractOdfApiError,
  formatUtilizationPct,
  getDisplaySiteName,
  getFrameAvailableCores,
  groupTraceHits,
  groupTrayPortsByModule,
  resolvePortState,
  sortOdfTraysForRackView,
} from './odfUtils';

const SAMPLE_PORT_OCCUPIED_FAULT: OdfPortRecord = {
  id: 'p-1',
  frame_id: 'f-1',
  tray_id: 't-1',
  tray_no: 1,
  tray_code: 'A01',
  port_no: 1,
  port_code: 'A01-01',
  status: 'fault',
  allocation_state: 'occupied',
  fault_flag: true,
  fault_reason: '衰耗超标',
  signal_status: 'unmonitored',
  fiber_type: 'OS2',
  connector_type: 'LC/UPC',
  a_device_id: 'dev-1',
  a_device_name: 'CORE-SW-01',
  a_interface_name: 'GE1/0/49',
  a_rack_name: 'R01',
  z_endpoint_type: 'device',
  z_device_id: 'dev-2',
  z_device_name: 'AGG-SW-02',
  z_interface_name: 'GE1/0/1',
  z_odf_frame_id: '',
  z_odf_port_code: '',
  z_peer_label: '',
  cable_tag: 'CAB-001',
  circuit_id: 'CIR-100',
  attenuation_db: 1.4,
  remarks: 'Core uplink',
  frame_name: 'ODF-01',
  site_name: '北京总部',
  site_label: '北京总部 (SITE-F287CF1C61EC)',
  room: '核心机房',
};

const SAMPLE_PORT_OCCUPIED_NORMAL: OdfPortRecord = {
  ...SAMPLE_PORT_OCCUPIED_FAULT,
  id: 'p-2',
  port_no: 2,
  port_code: 'A01-02',
  status: 'occupied',
  allocation_state: 'occupied',
  fault_flag: false,
  fault_reason: '',
  a_device_name: 'CORE-SW-02',
  a_interface_name: 'FortyGigE1/0/2',
  cable_tag: 'CAB-002',
  circuit_id: 'CIR-102',
};

const SAMPLE_PORT_FREE_FAULT: OdfPortRecord = {
  id: 'p-3',
  frame_id: 'f-1',
  tray_id: 't-1',
  tray_no: 1,
  tray_code: 'A01',
  port_no: 3,
  port_code: 'A01-03',
  status: 'fault',
  allocation_state: 'idle',
  fault_flag: true,
  fault_reason: '适配器端面污染',
  signal_status: 'unmonitored',
  fiber_type: 'OS2',
  connector_type: 'LC/UPC',
  a_device_id: '',
  a_device_name: '',
  a_interface_name: '',
  a_rack_name: '',
  z_endpoint_type: 'device',
  z_device_id: '',
  z_device_name: '',
  z_interface_name: '',
  z_odf_frame_id: '',
  z_odf_port_code: '',
  z_peer_label: '',
  cable_tag: '',
  circuit_id: '',
  attenuation_db: null,
  remarks: '',
};

const SAMPLE_PORT_RESERVED: OdfPortRecord = {
  ...SAMPLE_PORT_FREE_FAULT,
  id: 'p-4',
  port_no: 4,
  port_code: 'A01-04',
  status: 'reserved',
  allocation_state: 'reserved',
  fault_flag: false,
  fault_reason: '',
  remarks: '预留给二期扩容',
};

const SAMPLE_PORT_IDLE: OdfPortRecord = {
  ...SAMPLE_PORT_FREE_FAULT,
  id: 'p-5',
  port_no: 5,
  port_code: 'A01-05',
  status: 'idle',
  allocation_state: 'idle',
  fault_flag: false,
  fault_reason: '',
};

function buildNon48Ports(trayId: string, trayNo: number, trayCode: string, count: number, seed: OdfPortRecord[]): OdfPortRecord[] {
  const byNo = new Map(seed.map(p => [p.port_no, p]));
  const out: OdfPortRecord[] = [];
  for (let i = 1; i <= count; i += 1) {
    const existing = byNo.get(i);
    if (existing) {
      out.push(existing);
    } else {
      out.push({
        ...SAMPLE_PORT_IDLE,
        id: `${trayId}-p-${i}`,
        tray_id: trayId,
        tray_no: trayNo,
        tray_code: trayCode,
        port_no: i,
        port_code: `${trayCode}-${String(i).padStart(2, '0')}`,
      });
    }
  }
  return out;
}

const SAMPLE_FRAME_1: OdfFrameSummary = {
  id: 'f-1',
  site_id: 's-1',
  site_code: 'SITE-F287CF1C61EC',
  site_name: '北京总部',
  site_label: '北京总部 (SITE-F287CF1C61EC)',
  frame_code: 'ODF-01',
  name: 'ODF-01',
  vendor: 'Huawei',
  model: 'GPX147-36F',
  floor: '1F',
  room: '核心机房',
  row: 'A',
  rack_id: '',
  tray_count: 2,
  ports_per_tray: 24,
  total_cores: 36,
  occupied_cores: 2,
  reserved_cores: 1,
  fault_cores: 2,
  idle_cores: 33,
  allocatable_cores: 33,
  utilization_pct: 5.6,
  connector_type: 'LC/UPC',
  fiber_mode: 'mixed',
  status: 'active',
  remarks: '',
  trays: [
    {
      id: 't-1',
      tray_no: 1,
      tray_code: 'A01',
      label: '骨干熔配盘',
      port_count: 24,
      fiber_mode: 'OS2',
      connector_type: 'LC/UPC',
      occupied_count: 2,
      reserved_count: 1,
      fault_count: 2,
      idle_count: 21,
      ports: buildNon48Ports('t-1', 1, 'A01', 24, [
        SAMPLE_PORT_OCCUPIED_FAULT,
        SAMPLE_PORT_OCCUPIED_NORMAL,
        SAMPLE_PORT_FREE_FAULT,
        SAMPLE_PORT_RESERVED,
      ]),
    },
    {
      id: 't-2',
      tray_no: 2,
      tray_code: 'A02',
      label: '非标12芯熔配盘',
      port_count: 12,
      fiber_mode: 'OM4',
      connector_type: 'LC/UPC',
      occupied_count: 0,
      reserved_count: 0,
      fault_count: 0,
      idle_count: 12,
      ports: buildNon48Ports('t-2', 2, 'A02', 12, []),
    },
  ],
  active_links: [SAMPLE_PORT_OCCUPIED_FAULT, SAMPLE_PORT_OCCUPIED_NORMAL, SAMPLE_PORT_RESERVED],
};

const SAMPLE_FRAME_EMPTY: OdfFrameSummary = {
  id: 'f-empty',
  site_id: 's-2',
  site_code: 'SITE-SH002',
  site_name: '上海分部',
  site_label: '上海分部 (SITE-SH002)',
  frame_code: 'ODF-EMPTY',
  name: 'ODF-EMPTY',
  vendor: 'ZTE',
  model: 'ZXDF-0F',
  floor: '2F',
  room: '汇聚机房',
  row: 'B',
  rack_id: '',
  tray_count: 0,
  ports_per_tray: 0,
  total_cores: 0,
  occupied_cores: 0,
  reserved_cores: 0,
  fault_cores: 0,
  idle_cores: 0,
  allocatable_cores: 0,
  utilization_pct: null,
  connector_type: 'LC/UPC',
  fiber_mode: 'OS2',
  status: 'active',
  remarks: '',
  trays: [],
  active_links: [],
};

describe('odfUtils (P0-01 ~ P0-05 pure helpers)', () => {
  it('handles zero denominator safely without NaN', () => {
    expect(formatUtilizationPct(0, 0)).toBe('—');
    expect(formatUtilizationPct(5, 0)).toBe('—');
    expect(formatUtilizationPct(12, 48)).toBe('25%');
    expect(formatUtilizationPct(1, 3)).toBe('33.3%');
  });

  it('aggregates filtered frame stats accurately without double-subtracting fault', () => {
    const agg = aggregateFramesStats([SAMPLE_FRAME_1]);
    expect(agg.total_frames).toBe(1);
    expect(agg.total_cores).toBe(36);
    expect(agg.occupied_cores).toBe(2);
    expect(agg.reserved_cores).toBe(1);
    expect(agg.fault_cores).toBe(2);
    expect(getFrameAvailableCores(SAMPLE_FRAME_1)).toBe(33);
    expect(SAMPLE_FRAME_1.occupied_cores + SAMPLE_FRAME_1.reserved_cores + getFrameAvailableCores(SAMPLE_FRAME_1)).toBe(
      SAMPLE_FRAME_1.total_cores,
    );
  });

  it('decouples 3 independent status dimensions (occupied+fault, free+fault, unmonitored)', () => {
    const occFault = classifyPortThreeDimState(SAMPLE_PORT_OCCUPIED_FAULT);
    expect(occFault).toEqual({
      allocation: 'occupied',
      ops: 'fault',
      monitor: 'unmonitored',
    });

    const freeFault = classifyPortThreeDimState(SAMPLE_PORT_FREE_FAULT);
    expect(freeFault).toEqual({
      allocation: 'free',
      ops: 'fault',
      monitor: 'unmonitored',
    });

    const reserved = classifyPortThreeDimState(SAMPLE_PORT_RESERVED);
    expect(reserved).toEqual({
      allocation: 'reserved',
      ops: 'normal',
      monitor: 'unmonitored',
    });

    // Legacy fallback: status='fault' with A/Z connection still resolves as occupied + fault
    const legacy = resolvePortState({
      status: 'fault',
      a_device_name: 'SW-01',
    });
    expect(legacy.allocation).toBe('occupied');
    expect(legacy.hasFault).toBe(true);
    expect(legacy.monitoringStatus).toBe('unmonitored');
  });

  it('sorts trays top-to-bottom dynamically and groups non-48-core trays into cassettes', () => {
    expect(sortOdfTraysForRackView([])).toEqual([]);
    const sorted = sortOdfTraysForRackView(SAMPLE_FRAME_1.trays);
    expect(sorted.map(t => t.tray_code)).toEqual(['A02', 'A01']);

    const groups24 = groupTrayPortsByModule(SAMPLE_FRAME_1.trays[0].ports || []);
    expect(groups24).toHaveLength(2);
    expect(groups24[0].startPortNo).toBe(1);
    expect(groups24[0].endPortNo).toBe(12);
    expect(groups24[1].startPortNo).toBe(13);
    expect(groups24[1].endPortNo).toBe(24);

    const groups12 = groupTrayPortsByModule(SAMPLE_FRAME_1.trays[1].ports || []);
    expect(groups12).toHaveLength(1);
    expect(groups12[0].ports).toHaveLength(12);
  });

  it('strips internal SITE-* codes and builds Site -> Room -> ODF tree with human site_name only', () => {
    expect(getDisplaySiteName({ site_code: 'SITE-F287CF1C61EC', site_name: '北京总部' })).toBe('北京总部');
    expect(getDisplaySiteName({ site_label: '北京总部 (SITE-F287CF1C61EC)' })).toBe('北京总部');

    const tree = buildOdfResourceTree(
      [
        { id: 's-1', site_code: 'SITE-F287CF1C61EC', site_name: '北京总部' },
        { id: 's-2', site_code: 'SITE-SH002', site_name: '上海分部' },
      ],
      [SAMPLE_FRAME_1, SAMPLE_FRAME_EMPTY],
    );
    expect(tree).toHaveLength(2);
    expect(tree[0].siteName).toBe('北京总部');
    expect(tree[0].siteName).not.toContain('SITE-');
    expect(tree[0].rooms[0].roomName).toBe('核心机房');
    expect(tree[0].rooms[0].frames[0].name).toBe('ODF-01');
  });

  it('parses structured HTTP 409 dependency errors cleanly', () => {
    const err = extractOdfApiError(409, {
      detail: {
        code: 'ODF_DELETE_BLOCKED',
        message: 'Cannot delete ODF with active connections',
        details: {
          affected_trays: [{ tray_no: 1, tray_code: 'A01', active_port_count: 2 }],
          connected_ports: [{ port_code: 'A01-01', cable_tag: 'CAB-001' }],
        },
      },
    });
    expect(err).toBeInstanceOf(OdfApiError);
    expect(err.status).toBe(409);
    expect(err.code).toBe('ODF_DELETE_BLOCKED');
    expect(err.details?.affected_trays).toHaveLength(1);
  });

  it('groups multi-match trace hits by site and ODF frame for disambiguation', () => {
    const secondHit: OdfPortRecord = {
      ...SAMPLE_PORT_OCCUPIED_FAULT,
      id: 'p-9',
      frame_id: 'f-2',
      frame_name: 'ODF-02',
      site_name: '上海分部',
      site_label: '上海分部',
      room: '汇聚机房',
    };
    const grouped = groupTraceHits(
      [SAMPLE_PORT_OCCUPIED_FAULT, secondHit],
      new Map([[SAMPLE_FRAME_1.id, SAMPLE_FRAME_1]]),
    );
    expect(grouped.needsDisambiguation).toBe(true);
    expect(grouped.groups).toHaveLength(2);
    expect(grouped.groups[0].siteLabel).toBe('北京总部');
    expect(grouped.groups[1].siteLabel).toBe('上海分部');
  });
});

describe('OdfManagementTab P0 Workbench Refactor (P0-01 ~ P0-05)', () => {
  const scrollIntoViewMock = vi.fn();
  const fetchCalls: Array<{ url: string; method: string; body?: string }> = [];

  beforeEach(() => {
    scrollIntoViewMock.mockClear();
    fetchCalls.length = 0;
    Element.prototype.scrollIntoView = scrollIntoViewMock;

    vi.stubGlobal(
      'fetch',
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || 'GET';
        fetchCalls.push({
          url,
          method,
          body: typeof init?.body === 'string' ? init.body : undefined,
        });

        if (url.includes('/cmdb/sites')) {
          return new Response(
            JSON.stringify({
              success: true,
              data: [
                { id: 's-1', site_code: 'SITE-F287CF1C61EC', site_name: '北京总部' },
                { id: 's-2', site_code: 'SITE-SH002', site_name: '上海分部' },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/odf/frames/f-1/ports/') && url.endsWith('/fault') && method === 'PATCH') {
          return new Response(JSON.stringify({ success: true, data: { ok: true } }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });
        }
        if (url.includes('/odf/frames/f-1/ports/') && method === 'PUT') {
          return new Response(JSON.stringify({ success: true, data: { ok: true } }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });
        }
        if (url.includes('/odf/frames/f-1') && method === 'DELETE') {
          return new Response(
            JSON.stringify({
              detail: {
                code: 'ODF_DELETE_BLOCKED',
                message: '该 ODF 存在活跃跳纤，禁止删除',
                details: {
                  affected_trays: [{ tray_no: 1, tray_code: 'A01', active_port_count: 2 }],
                  connected_ports: [{ port_code: 'A01-01', cable_tag: 'CAB-001' }],
                },
              },
            }),
            { status: 409, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/odf/path-trace')) {
          return new Response(
            JSON.stringify({
              success: true,
              data: {
                start: { frame_id: 'f-1', frame_name: 'ODF-01', frame_code: 'ODF-01', port_code: 'A01-01' },
                direction: 'both',
                path_status: 'complete',
                hop_count: 1,
                total_attenuation_db: 0.42,
                hops: [
                  {
                    frame_id: 'f-1',
                    frame_name: 'ODF-01',
                    frame_code: 'ODF-01',
                    port_code: 'A01-01',
                    fiber_type: 'OS2',
                    connector_type: 'LC/UPC',
                    a_endpoint: {
                      device_name: 'S6850-5',
                      interface_name: 'FortyGigE1/0/53',
                      rack_name: 'J-01',
                    },
                    z_endpoint: {
                      type: 'device',
                      device_name: 'CORE-SW-02',
                      interface_name: 'Eth1/1',
                      peer_label: 'CORE-SW-02 Eth1/1',
                    },
                    cable_tag: 'CAB-001',
                    attenuation_db: 0.42,
                    fault_flag: true,
                  },
                ],
                warnings: [{ code: 'PORT_FAULT_FLAGGED', message: '端口 ODF-01 A01-01 存在故障标记。' }],
              },
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/odf/trace')) {
          return new Response(
            JSON.stringify({
              success: true,
              data: [
                SAMPLE_PORT_OCCUPIED_FAULT,
                {
                  ...SAMPLE_PORT_OCCUPIED_FAULT,
                  id: 'p-9',
                  frame_id: 'f-2',
                  frame_name: 'ODF-02',
                  site_name: '上海分部',
                  site_label: 'SITE-SH002 上海分部',
                  room: '汇聚机房',
                },
              ],
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/odf/frames/f-1/detail')) {
          return new Response(JSON.stringify({ success: true, data: SAMPLE_FRAME_1 }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });
        }
        if (url.includes('/odf/frames/f-empty/detail')) {
          return new Response(JSON.stringify({ success: true, data: SAMPLE_FRAME_EMPTY }), {
            status: 200,
            headers: { 'Content-Type': 'application/json' },
          });
        }
        if (url.includes('/odf/frames')) {
          const allFrames = [SAMPLE_FRAME_1, SAMPLE_FRAME_EMPTY];
          const filtered = url.includes('site_id=s-2')
            ? [SAMPLE_FRAME_EMPTY]
            : url.includes('site_id=s-1')
              ? [SAMPLE_FRAME_1]
              : allFrames;
          return new Response(
            JSON.stringify({ success: true, data: filtered }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        if (url.includes('/odf/stats')) {
          return new Response(
            JSON.stringify({
              success: true,
              data: {
                total_frames: 2,
                total_trays: 2,
                total_cores: 36,
                occupied_cores: 2,
                reserved_cores: 1,
                fault_cores: 2,
                idle_cores: 33,
                allocatable_cores: 33,
                utilization_pct: 5.6,
              },
            }),
            { status: 200, headers: { 'Content-Type': 'application/json' } },
          );
        }
        return new Response(JSON.stringify({ success: true, data: [] }), {
          status: 200,
          headers: { 'Content-Type': 'application/json' },
        });
      }),
    );
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
  });

  it('P0-01 & P0-02: renders compact 2-row header, unified collapsible tree, default 整架视图 with non-48 trays, and clean empty ODF switch', async () => {
    render(<OdfManagementTab language="zh" />);

    // Default view is full-rack overview (整架视图)
    await waitFor(() => {
      expect(document.querySelector('[data-odf-view="frame-overview"]')).toBeTruthy();
    });

    // No internal SITE-* code leaked anywhere in visible DOM
    expect(screen.queryByText(/SITE-F287CF1C61EC/)).toBeNull();
    expect(screen.queryByText(/SITE-SH002/)).toBeNull();

    // Scoped summary strip explicitly marked 当前 ODF and never double-subtracts fault (36 = 2 + 1 + 33)
    const summaryStrip = document.querySelector('[data-odf-summary-strip="true"]');
    expect(summaryStrip?.textContent).toContain('当前 ODF');
    expect(summaryStrip?.textContent).toContain('容量 36 芯');
    expect(summaryStrip?.textContent).toContain('已占用 2');
    expect(summaryStrip?.textContent).toContain('预留 1');
    expect(summaryStrip?.textContent).toContain('可分配 33');
    expect(summaryStrip?.textContent).toContain('故障 2');

    // Default overview shows active trays sorted by usage first (A01 active; empty A02 collapsed)
    expect(
      Array.from(document.querySelectorAll('[data-overview-tray]')).map(el =>
        el.getAttribute('data-overview-tray'),
      ),
    ).toEqual(['A01']);
    // Expanding empty trays + switching to physical slot order reveals A02 (12-core) above A01 (24-core)
    fireEvent.click(screen.getByText('展开其余 1 个未使用的空熔配盘'));
    fireEvent.click(screen.getByText('按盘位序'));
    const overviewTrays = Array.from(document.querySelectorAll('[data-overview-tray]'));
    expect(overviewTrays.map(el => el.getAttribute('data-overview-tray'))).toEqual(['A02', 'A01']);
    expect(overviewTrays[0].querySelectorAll('[data-overview-port]')).toHaveLength(12);
    expect(overviewTrays[1].querySelectorAll('[data-overview-port]')).toHaveLength(24);

    // Drawer is CLOSED by default (on-demand)
    expect(screen.queryByLabelText('端子详情抽屉')).toBeNull();

    // Unified collapsible resource tree toggle
    fireEvent.click(screen.getByLabelText('收起资源树'));
    expect(screen.getByLabelText('展开资源树')).toBeTruthy();
    fireEvent.click(screen.getByLabelText('展开资源树'));

    // Switching to empty ODF-EMPTY clears stale tray/port state and renders 0-tray empty state
    fireEvent.click(screen.getByText('ODF-EMPTY'));
    await waitFor(() => {
      expect(screen.getByText('当前 ODF 暂无已配置的熔配盘')).toBeTruthy();
    });
    expect(document.querySelector('[data-overview-tray="A01"]')).toBeNull();
  });

  it('P0-02, P0-03 & P0-04: drills down 整架视图 -> 单盘视图 with untruncated ports, 3-dim states, on-demand drawer, Esc close, and returns to 整架总览', async () => {
    render(<OdfManagementTab language="zh" />);

    await waitFor(() => {
      expect(document.querySelector('[data-overview-tray="A01"]')).toBeTruthy();
    });

    // Click tray A01 in overview -> drills into 单盘视图 (OdfTrayPortMatrix)
    fireEvent.click(document.querySelector('[data-overview-tray="A01"]')!);
    await waitFor(() => {
      expect(document.querySelector('[data-odf-view="tray-matrix"]')).toBeTruthy();
    });

    // Light theme default + Dark toggle
    const matrixPanel = document.querySelector('[data-matrix-theme]');
    expect(matrixPanel?.getAttribute('data-matrix-theme')).toBe('light');
    fireEvent.click(screen.getByText('深色面板'));
    expect(matrixPanel?.getAttribute('data-matrix-theme')).toBe('dark');

    // Full untruncated 2-digit port numbers and 3-dimensional status attributes
    const port1 = document.querySelector('[data-port-code="A01-01"]') as HTMLElement;
    const port3 = document.querySelector('[data-port-code="A01-03"]') as HTMLElement;
    const port4 = document.querySelector('[data-port-code="A01-04"]') as HTMLElement;
    expect(port1).toBeTruthy();
    expect(port1.textContent).toContain('01');
    expect(port1.textContent).not.toContain('CORE-SW-01'); // Never cram device string inside narrow cell
    expect(port1.getAttribute('data-allocation')).toBe('occupied');
    expect(port1.getAttribute('data-ops')).toBe('fault');
    expect(port1.getAttribute('data-monitor')).toBe('unmonitored');

    expect(port3.textContent).toContain('03');
    expect(port3.getAttribute('data-allocation')).toBe('free');
    expect(port3.getAttribute('data-ops')).toBe('fault');
    expect(port3.getAttribute('data-monitor')).toBe('unmonitored');

    expect(port4.textContent?.trim()).toBe('04');
    expect(port4.getAttribute('data-allocation')).toBe('reserved');
    expect(port4.getAttribute('data-ops')).toBe('normal');

    // Drawer still closed before clicking a port
    expect(screen.queryByLabelText('端子详情抽屉')).toBeNull();

    // Clicking port opens on-demand PortDetailDrawer in non-destructive read-only view with 3-dim info
    fireEvent.click(port1);
    const drawer = screen.getByLabelText('端子详情抽屉');
    expect(drawer).toBeTruthy();
    expect(within(drawer).getByText(/只读详情视图/)).toBeTruthy();
    expect(within(drawer).getByText('CORE-SW-01')).toBeTruthy();
    expect(within(drawer).getByText('分配状态')).toBeTruthy();
    expect(within(drawer).getByText('运维状态')).toBeTruthy();
    expect(within(drawer).getByText('监测状态')).toBeTruthy();
    expect(within(drawer).getByText('未监测')).toBeTruthy();

    // Pressing Escape closes drawer cleanly without losing tray-matrix view
    fireEvent.keyDown(document, { key: 'Escape' });
    await waitFor(() => {
      expect(screen.queryByLabelText('端子详情抽屉')).toBeNull();
    });
    expect(document.querySelector('[data-odf-view="tray-matrix"]')).toBeTruthy();

    // Return to Full-Rack Overview via ← 返回整架总览
    fireEvent.click(screen.getByText('返回整架总览'));
    await waitFor(() => {
      expect(document.querySelector('[data-odf-view="frame-overview"]')).toBeTruthy();
    });
  });

  it('P0-05 regression: preserves edit jumper, fault toggle, confirmed release, CSV export, global trace disambiguation, and safe delete 409', async () => {
    const createObjectUrlMock = vi.fn(() => 'blob:odf-csv-mock');
    const revokeObjectUrlMock = vi.fn();
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = createObjectUrlMock;
    URL.revokeObjectURL = revokeObjectUrlMock;

    try {
      render(<OdfManagementTab language="zh" initialPanelId="t-1" />);

      // Deep-linked initialPanelId="t-1" opens directly in 单盘视图 on tray A01
      await waitFor(() => {
        expect(document.querySelector('[data-odf-view="tray-matrix"]')).toBeTruthy();
        expect(document.querySelector('[data-port-code="A01-01"]')).toBeTruthy();
      });

      // Open drawer on A01-01
      fireEvent.click(document.querySelector('[data-port-code="A01-01"]')!);
      const drawer = screen.getByLabelText('端子详情抽屉');

      // 1. Fault toggle (PATCH /fault)
      fireEvent.click(within(drawer).getByText('清除故障'));
      await waitFor(() => {
        expect(fetchCalls.some(c => c.method === 'PATCH' && c.url.includes('/ports/1/1/fault'))).toBe(true);
      });

      // 2. Edit jumper save (PUT /ports/1/1)
      fireEvent.click(within(drawer).getByText('编辑跳纤'));
      fireEvent.click(within(drawer).getByText('保存跳纤'));
      await waitFor(() => {
        expect(fetchCalls.some(c => c.method === 'PUT' && c.url.includes('/ports/1/1'))).toBe(true);
      });

      // 3. Confirmed port release
      fireEvent.click(within(drawer).getByText('释放端子'));
      fireEvent.click(within(drawer).getByText('确认释放'));
      await waitFor(() => {
        expect(
          fetchCalls.some(
            c => c.method === 'PUT' && c.url.includes('/ports/1/1') && c.body?.includes('"allocation_state":"idle"'),
          ),
        ).toBe(true);
      });

      // Close drawer
      fireEvent.keyDown(document, { key: 'Escape' });

      // 4. CSV export
      fireEvent.click(screen.getByText('CSV'));
      expect(createObjectUrlMock).toHaveBeenCalledTimes(1);
      expect(revokeObjectUrlMock).toHaveBeenCalledTimes(1);

      // 5. Global optical path search + multi-match disambiguation
      const searchInput = screen.getByPlaceholderText('搜索设备 / 接口 / 端子…');
      fireEvent.change(searchInput, { target: { value: 'A01-01' } });
      fireEvent.click(screen.getByText('追溯'));
      await waitFor(() => {
        expect(screen.getByText('多目标消歧')).toBeTruthy();
        expect(screen.getByText('北京总部 / 核心机房 / ODF-01')).toBeTruthy();
        expect(screen.getByText('上海分部 / 汇聚机房 / ODF-02')).toBeTruthy();
      });

      // 6. Safe Delete Modal via Row 1 More menu -> surfaces HTTP 409 details
      fireEvent.click(screen.getByLabelText('当前 ODF 操作 ODF-01'));
      fireEvent.click(screen.getByText('安全删除'));
      expect(screen.getByRole('dialog')).toBeTruthy();
      fireEvent.click(screen.getByText('确认删除'));
      await waitFor(() => {
        expect(screen.getByText(/ODF_DELETE_BLOCKED/)).toBeTruthy();
        expect(screen.getByText(/A01-01 \[CAB-001\]/)).toBeTruthy();
      });
      fireEvent.click(screen.getByText('取消'));
    } finally {
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });

  it('P0-02/P0-04 stale-state safety: clears PortDetailDrawer on tray switch and filter-triggered ODF auto-switch', async () => {
    render(<OdfManagementTab language="zh" initialPanelId="t-1" />);

    await waitFor(() => {
      expect(document.querySelector('[data-port-code="A01-01"]')).toBeTruthy();
    });

    // Open drawer on tray A01 port A01-01
    fireEvent.click(document.querySelector('[data-port-code="A01-01"]')!);
    expect(screen.getByLabelText('端子详情抽屉')).toBeTruthy();
    expect(within(screen.getByLabelText('端子详情抽屉')).getByText('A01-01')).toBeTruthy();

    // Switch tray A01 -> A02 via quick tray switcher -> drawer must close cleanly (no A02 / A01-01 mismatch)
    fireEvent.click(screen.getByLabelText('上一盘'));
    await waitFor(() => {
      expect(document.querySelector('[data-port-code="A02-01"]')).toBeTruthy();
      expect(screen.queryByLabelText('端子详情抽屉')).toBeNull();
    });

    // Open drawer on A02-01, then change site filter to s-2 (triggering auto-switch to ODF-EMPTY)
    fireEvent.click(document.querySelector('[data-port-code="A02-01"]')!);
    expect(screen.getByLabelText('端子详情抽屉')).toBeTruthy();

    const siteSelect = screen.getByLabelText('按站点筛选');
    fireEvent.change(siteSelect, { target: { value: 's-2' } });

    await waitFor(() => {
      expect(screen.getByText('当前 ODF 暂无已配置的熔配盘')).toBeTruthy();
      expect(screen.queryByLabelText('端子详情抽屉')).toBeNull();
    });
  });

  it('prevents virtual free ports with null/empty id from exploding tooltips and runs bidirectional /odf/path-trace from drawer', async () => {
    render(<OdfManagementTab language="zh" initialPanelId="t-2" />);

    await waitFor(() => {
      expect(document.querySelector('[data-port-code="A02-01"]')).toBeTruthy();
    });

    // Zero tooltips should render initially even on trays with free virtual ports
    expect(screen.queryAllByRole('tooltip')).toHaveLength(0);

    // Hovering a single port shows exactly 1 tooltip
    const port01 = document.querySelector('[data-port-code="A02-01"]')!;
    fireEvent.mouseEnter(port01);
    expect(screen.queryAllByRole('tooltip')).toHaveLength(1);
    fireEvent.mouseLeave(port01);
    expect(screen.queryAllByRole('tooltip')).toHaveLength(0);

    // Clicking 光路追溯 in PortDetailDrawer calls /odf/path-trace and renders bidirectional hop chain
    fireEvent.click(screen.getByLabelText('下一盘'));
    await waitFor(() => {
      expect(document.querySelector('[data-port-code="A01-01"]')).toBeTruthy();
    });
    fireEvent.click(document.querySelector('[data-port-code="A01-01"]')!);
    const drawer = screen.getByLabelText('端子详情抽屉');
    fireEvent.click(within(drawer).getByText('光路追踪'));

    await waitFor(() => {
      const dialog = screen.getByRole('dialog', { name: '端到端双向光路追溯' });
      expect(dialog).toBeTruthy();
      expect(within(dialog).getByText(/完整端到端链路/)).toBeTruthy();
      expect(within(dialog).getByText(/CORE-SW-02/)).toBeTruthy();
    });
  });
});
