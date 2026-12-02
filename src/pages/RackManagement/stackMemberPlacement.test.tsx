import React from 'react';
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import {
  formatStackMemberBadge,
  normalizeRackToVM,
} from './adapters/rackViewModel';
import RackElevation from './components/RackElevation';
import { RackReadonlyInspector } from './components/RackReadonlyInspector';
import { RackDeviceTooltip } from './Rack3D/RackDeviceTooltip';
import { AssetReadonlyDetailInner, normalizeAssetApiRow } from '../../components/AssetReadonlyDetail';
import RackManagementTab, { isAssetAvailableForMount } from './index';
import type { RackDevice, RackLayout } from './types';

function makeStackDevice(overrides: Partial<RackDevice> & { id: string; name: string }): RackDevice {
  return {
    rack_id: 'rack-1',
    device_type_id: 'dt-sw-1u',
    start_u: 40,
    position: 'front',
    mount_kind: 'u_mount',
    height_u: 1,
    placement_status: 'confirmed',
    status: 'active',
    serial_number: 'SN-M1',
    asset_id: 'asset-stack-1',
    network_ip: '10.1.1.1',
    network_hostname: 'CORE-SW',
    model: 'S6850-56HF',
    vendor: 'H3C',
    u_height: 1,
    device_role: 'switch',
    is_full_depth: 0,
    stack_member_id: 'sm-1',
    stack_member_number: 1,
    stack_member_role: 'master',
    stack_member_sn: 'SN-M1',
    stack_member_presence: 'online',
    stack_peer_count: 2,
    ...overrides,
  };
}

function makeRackLayout(overrides: Partial<RackLayout> & { id: string; name: string }): RackLayout {
  return {
    datacenter: 'DC-01',
    room: 'A1',
    row: 'Row-A',
    total_u: 42,
    description: '',
    status: 'active',
    site_id: 'site-1',
    site_name: '武汉主站点',
    devices: [],
    front_used: 0,
    rear_used: 0,
    total_used: 0,
    available_u: 42,
    ...overrides,
  };
}

function jsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'Content-Type': 'application/json' },
  });
}

describe('Stack member rack placement — pure helpers, ViewModel & badges', () => {
  afterEach(() => {
    cleanup();
  });

  it('never hides multi-member stack assets or assets with unplaced members even when same asset/IP is already in rack', () => {
    const installed = {
      ids: new Set(['asset-stack-1', 'asset-single-1']),
      snSet: new Set(['sn-m1', 'sn-single']),
      nameSet: new Set(['core-sw', 'edge-fw']),
    };

    expect(
      isAssetAvailableForMount(
        {
          id: 'asset-stack-1',
          hostname: 'CORE-SW',
          asset_tag: 'SW-01',
          serial_number: 'SN-M1',
          stack_member_count: 2,
          unplaced_member_count: 1,
        },
        installed,
      ),
    ).toBe(true);

    expect(
      isAssetAvailableForMount(
        {
          id: 'asset-stack-1',
          hostname: 'CORE-SW',
          asset_tag: 'SW-01',
          serial_number: 'SN-M1',
          stack_member_count: 2,
          unplaced_member_count: 0,
        },
        installed,
      ),
    ).toBe(true);

    expect(
      isAssetAvailableForMount(
        {
          id: 'asset-single-1',
          hostname: 'EDGE-FW',
          asset_tag: 'FW-01',
          serial_number: 'SN-SINGLE',
          stack_member_count: 0,
          unplaced_member_count: 0,
        },
        installed,
      ),
    ).toBe(false);
  });

  it('normalizes same-rack multi-member stack devices with distinct placement IDs, member SNs, shared IP, and zero false conflicts', () => {
    const layout = makeRackLayout({
      id: 'rack-1',
      name: 'R01',
      total_used: 2,
      available_u: 40,
      devices: [
        makeStackDevice({
          id: 'rd-1',
          name: 'CORE-SW / Member 1',
          start_u: 40,
          stack_member_id: 'sm-1',
          stack_member_number: 1,
          stack_member_role: 'master',
          stack_member_sn: 'SN-M1',
        }),
        makeStackDevice({
          id: 'rd-2',
          name: 'CORE-SW / Member 2',
          start_u: 39,
          serial_number: 'SN-M2',
          stack_member_id: 'sm-2',
          stack_member_number: 2,
          stack_member_role: 'standby',
          stack_member_sn: 'SN-M2',
        }),
      ],
    });

    const vm = normalizeRackToVM(layout);
    expect(vm.validDevices).toHaveLength(2);
    expect(vm.invalidDevices).toHaveLength(0);
    expect(vm.usedU).toBe(2);
    expect(vm.validDevices.map(d => d.id)).toEqual(['rd-1', 'rd-2']);
    expect(vm.validDevices.map(d => d.stackMemberId)).toEqual(['sm-1', 'sm-2']);
    expect(vm.validDevices.map(d => d.serialNumber)).toEqual(['SN-M1', 'SN-M2']);
    expect(vm.validDevices.map(d => d.networkIp)).toEqual(['10.1.1.1', '10.1.1.1']);
    expect(formatStackMemberBadge(vm.validDevices[0].stackMemberNumber, vm.validDevices[0].stackMemberRole)).toBe('M1 · Master');
    expect(formatStackMemberBadge(vm.validDevices[1].stackMemberNumber, vm.validDevices[1].stackMemberRole)).toBe('M2 · Standby');
    expect(formatStackMemberBadge(3, 'unknown')).toBe('M3');
    expect(formatStackMemberBadge(null, 'master')).toBeNull();
  });

  it('renders distinct 2D elevation entries and member badges for same-IP stack peers', () => {
    const layout = makeRackLayout({
      id: 'rack-1',
      name: 'R01',
      total_u: 10,
      total_used: 2,
      available_u: 8,
      devices: [
        makeStackDevice({
          id: 'rd-1',
          name: 'CORE-SW / Member 1',
          start_u: 8,
          stack_member_id: 'sm-1',
          stack_member_number: 1,
          stack_member_role: 'master',
          stack_member_sn: 'SN-M1',
        }),
        makeStackDevice({
          id: 'rd-2',
          name: 'CORE-SW / Member 2',
          start_u: 7,
          serial_number: 'SN-M2',
          stack_member_id: 'sm-2',
          stack_member_number: 2,
          stack_member_role: 'standby',
          stack_member_sn: 'SN-M2',
        }),
      ],
    });

    const { container } = render(
      <RackElevation
        layout={layout}
        viewSide="front"
        zh
        collapseEmpty={false}
        onDeviceMove={vi.fn(async () => {})}
      />,
    );

    expect(container.querySelector('[data-device-id="rd-1"]')).toBeTruthy();
    expect(container.querySelector('[data-device-id="rd-2"]')).toBeTruthy();
    expect(screen.getByText('M1 · Master')).toBeTruthy();
    expect(screen.getByText('M2 · Standby')).toBeTruthy();
  });

  it('renders member badge, physical SN, and shared IP consistently in RackReadonlyInspector and 3D RackDeviceTooltip', () => {
    const layout = makeRackLayout({
      id: 'rack-1',
      name: 'R01',
      devices: [
        makeStackDevice({
          id: 'rd-1',
          name: 'CORE-SW / Member 1',
          start_u: 40,
          stack_member_id: 'sm-1',
          stack_member_number: 1,
          stack_member_role: 'master',
          stack_member_sn: 'SN-M1-UNIQUE',
          network_ip: '10.1.1.1',
        }),
      ],
    });
    const deviceVM = normalizeRackToVM(layout).validDevices[0];

    vi.spyOn(globalThis, 'fetch').mockImplementation(async () => jsonResponse({ success: true, data: [] }));
    render(<RackReadonlyInspector device={deviceVM} zh />);
    expect(screen.getByText('M1 · Master')).toBeTruthy();
    expect(screen.getByText('SN-M1-UNIQUE')).toBeTruthy();
    expect(screen.getByText(/10\.1\.1\.1/)).toBeTruthy();

    cleanup();

    render(<RackDeviceTooltip device={deviceVM} onOpenDetail={vi.fn()} zh />);
    expect(screen.getByText('M1 · Master')).toBeTruthy();
    expect(screen.getByText(/SN: SN-M1-UNIQUE/)).toBeTruthy();
    expect(screen.getByText(/10\.1\.1\.1/)).toBeTruthy();
  });

  it('renders stack_members in CMDB AssetReadonlyDetailInner with presence, conflict badge, rack slot, and jump callback', () => {
    const onJump = vi.fn();
    const asset = normalizeAssetApiRow({
      id: 'asset-stack-1',
      asset_type: 'network_device',
      asset_tag: 'CORE-SW',
      hostname: 'CORE-SW',
      management_ip: '10.1.1.1',
      serial_number: 'SN-M1',
      stack_members: [
        {
          id: 'sm-1',
          asset_id: 'asset-stack-1',
          member_number: 1,
          role: 'master',
          serial_number: 'SN-M1',
          model: 'S6850',
          u_height: 1,
          presence_status: 'online',
          identity_status: 'confirmed',
          is_placed: true,
          placement_id: 'rd-1',
          rack_id: 'rack-1',
          rack_name: 'R01',
          start_u: 40,
        },
        {
          id: 'sm-2',
          asset_id: 'asset-stack-1',
          member_number: 2,
          role: 'standby',
          serial_number: 'SN-M2',
          model: 'S6850',
          u_height: 1,
          presence_status: 'offline',
          identity_status: 'sn_conflict',
          is_placed: false,
          placement_id: null,
          rack_id: null,
          rack_name: null,
          start_u: null,
        },
      ],
    });

    render(<AssetReadonlyDetailInner asset={asset} zh onJumpToRack={onJump} />);
    expect(screen.getByText('堆叠物理成员')).toBeTruthy();
    expect(screen.getByText('1/2 已上架')).toBeTruthy();
    expect(screen.getByText('M1 · Master')).toBeTruthy();
    expect(screen.getByText('M2 · Standby')).toBeTruthy();
    expect(screen.getByText('SN 冲突')).toBeTruthy();
    expect(screen.getByText('R01 / U40')).toBeTruthy();
    expect(screen.getByText('待上架')).toBeTruthy();

    fireEvent.click(screen.getByRole('button', { name: '跳转机柜' }));
    expect(onJump).toHaveBeenCalledWith('rack-1', 'rd-1');
  });
});

describe('RackManagementTab — two-step stack mount, search & jump, cross-rack move, safe unmount', () => {
  const rack1Summary = {
    id: 'rack-1',
    name: 'R01',
    datacenter: 'DC-01',
    room: 'A1',
    row: 'Row-A',
    total_u: 42,
    description: '',
    status: 'active',
    created_at: '',
    updated_at: '',
    site_id: 'site-1',
    site_label: 'DC-01',
    location_id: 'room-child',
    device_count: 1,
    front_used: 1,
    rear_used: 0,
    used_u: 1,
    available_u: 41,
    u_utilization_pct: 2.4,
    power_used_watts: 120,
    power_utilization_pct: 1,
    monitored_device_count: 1,
    healthy_device_count: 1,
    offline_device_count: 0,
    unknown_monitoring_device_count: 0,
    unlinked_asset_count: 0,
    unmonitored_device_count: 0,
    invalid_device_count: 0,
    health_status: 'healthy',
    data_quality_status: 'complete',
  };

  const rack2Summary = {
    ...rack1Summary,
    id: 'rack-2',
    name: 'R02',
  };

  const rack1Layout = makeRackLayout({
    id: 'rack-1',
    name: 'R01',
    total_used: 1,
    available_u: 41,
    devices: [
      makeStackDevice({
        id: 'rd-1',
        rack_id: 'rack-1',
        name: 'CORE-SW / Member 1',
        start_u: 40,
        stack_member_id: 'sm-1',
        stack_member_number: 1,
        stack_member_role: 'master',
        stack_member_sn: 'SN-M1',
      }),
    ],
  });

  const rack2Layout = makeRackLayout({
    id: 'rack-2',
    name: 'R02',
    total_used: 1,
    available_u: 41,
    devices: [
      makeStackDevice({
        id: 'rd-2',
        rack_id: 'rack-2',
        name: 'CORE-SW / Member 2',
        start_u: 38,
        serial_number: 'SN-M2',
        stack_member_id: 'sm-2',
        stack_member_number: 2,
        stack_member_role: 'standby',
        stack_member_sn: 'SN-M2',
      }),
    ],
  });

  let postBodies: Array<{ url: string; body: Record<string, unknown> }> = [];
  let patchBodies: Array<{ url: string; body: Record<string, unknown> }> = [];
  let patchShouldFail = false;
  let roomChildSummaryItems: typeof rack1Summary[] | null = null;
  let roomCatalog: Array<Record<string, unknown>> = [];
  let rackSummaryRequests: string[] = [];

  beforeEach(() => {
    postBodies = [];
    patchBodies = [];
    patchShouldFail = false;
    roomChildSummaryItems = null;
    roomCatalog = [];
    rackSummaryRequests = [];
    vi.spyOn(globalThis, 'fetch').mockImplementation(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === 'string' ? input : input instanceof URL ? input.toString() : input.url;
      const method = (init?.method || 'GET').toUpperCase();

      if (url.includes('/api/racks/summary')) {
        rackSummaryRequests.push(url);
        const locationId = new URL(url, 'http://localhost').searchParams.get('location_id');
        const items = locationId === 'room-child' && roomChildSummaryItems !== null
          ? roomChildSummaryItems
          : [rack1Summary, rack2Summary];
        return jsonResponse({
          success: true,
          data: { items, total: items.length, page: 1, page_size: 48 },
        });
      }
      if (url.includes('/api/racks/stats')) {
        return jsonResponse({
          success: true,
          data: { total_racks: 2, total_devices: 2, total_u: 84, used_u: 2, utilization: 2.4 },
        });
      }
      if (url.includes('/api/cmdb/sites')) {
        return jsonResponse({ success: true, data: [{ id: 'site-1', site_code: 'DC-01', site_name: 'DC-01' }] });
      }
      if (url.includes('/api/locations')) {
        return jsonResponse({ success: true, data: roomCatalog });
      }
      if (url.includes('/api/spatial/plans') || url.includes('/api/rack-types')) {
        return jsonResponse({ success: true, data: [] });
      }
      if (url.includes('/api/device-types')) {
        return jsonResponse({
          success: true,
          data: [
            {
              id: 'dt-sw-1u',
              vendor: 'H3C',
              model: 'S6850-56HF',
              u_height: 1,
              device_role: 'switch',
              is_full_depth: 0,
              description: '',
            },
          ],
        });
      }
      if (url.includes('/api/device-health/overview')) {
        return jsonResponse({ success: true, data: [] });
      }
      if (url.includes('/api/racks/rack-1/layout')) {
        return jsonResponse({ success: true, data: rack1Layout });
      }
      if (url.includes('/api/racks/rack-2/layout')) {
        return jsonResponse({ success: true, data: rack2Layout });
      }
      if (url.includes('/api/racks/placements/search')) {
        return jsonResponse({
          success: true,
          data: [
            {
              id: 'rd-1',
              placement_id: 'rd-1',
              name: 'CORE-SW / Member 1',
              rack_id: 'rack-1',
              rack_name: 'R01',
              start_u: 40,
              height_u: 1,
              position: 'front',
              asset_id: 'asset-stack-1',
              network_ip: '10.1.1.1',
              network_hostname: 'CORE-SW',
              serial_number: 'SN-M1',
              stack_member_id: 'sm-1',
              stack_member_number: 1,
              stack_member_role: 'master',
              stack_member_sn: 'SN-M1',
              stack_peer_count: 2,
            },
            {
              id: 'rd-2',
              placement_id: 'rd-2',
              name: 'CORE-SW / Member 2',
              rack_id: 'rack-2',
              rack_name: 'R02',
              start_u: 38,
              height_u: 1,
              position: 'front',
              asset_id: 'asset-stack-1',
              network_ip: '10.1.1.1',
              network_hostname: 'CORE-SW',
              serial_number: 'SN-M2',
              stack_member_id: 'sm-2',
              stack_member_number: 2,
              stack_member_role: 'standby',
              stack_member_sn: 'SN-M2',
              stack_peer_count: 2,
            },
          ],
        });
      }
      if (url.includes('/api/assets/asset-stack-1/stack-members') && method === 'GET') {
        return jsonResponse({
          items: [
            {
              id: 'sm-1',
              asset_id: 'asset-stack-1',
              member_number: 1,
              role: 'master',
              serial_number: 'SN-M1',
              model: 'S6850-56HF',
              u_height: 1,
              presence_status: 'online',
              identity_status: 'confirmed',
              is_placed: true,
              placement_id: 'rd-1',
              rack_id: 'rack-1',
              rack_name: 'R01',
              start_u: 40,
              position: 'front',
            },
            {
              id: 'sm-2',
              asset_id: 'asset-stack-1',
              member_number: 2,
              role: 'standby',
              serial_number: 'SN-M2',
              model: 'S6850-56HF',
              u_height: 1,
              presence_status: 'online',
              identity_status: 'confirmed',
              is_placed: false,
              placement_id: null,
              rack_id: null,
              rack_name: null,
              start_u: null,
              position: null,
            },
          ],
        });
      }
      if (url.includes('/api/assets/asset-stack-1') && !url.includes('stack-members')) {
        return jsonResponse({
          id: 'asset-stack-1',
          asset_type: 'network_device',
          asset_tag: 'CORE-SW',
          hostname: 'CORE-SW',
          vendor: 'H3C',
          model: 'S6850-56HF',
          serial_number: 'SN-M1',
          management_ip: '10.1.1.1',
          status: 'active',
          lifecycle_status: 'production',
        });
      }
      if (url.includes('/api/assets?')) {
        return jsonResponse({
          total: 1,
          items: [
            {
              id: 'asset-stack-1',
              asset_tag: 'CORE-SW',
              hostname: 'CORE-SW',
              vendor: 'H3C',
              model: 'S6850-56HF',
              serial_number: 'SN-M1',
              management_ip: '10.1.1.1',
              status: 'active',
              u_height: 1,
              stack_member_count: 2,
              placed_member_count: 1,
              unplaced_member_count: 1,
            },
          ],
        });
      }
      if (url.includes('/api/racks/rack-1/placements') && method === 'POST') {
        const parsed = JSON.parse(String(init?.body || '{}'));
        postBodies.push({ url, body: parsed });
        return jsonResponse({ success: true, data: { id: 'rd-new', ...parsed } });
      }
      if (url.includes('/api/rack-placements/') && method === 'PATCH') {
        const parsed = JSON.parse(String(init?.body || '{}'));
        patchBodies.push({ url, body: parsed });
        if (patchShouldFail) {
          return jsonResponse({ success: false, detail: '目标机柜 U38 已被占用' }, 409);
        }
        return jsonResponse({ success: true, data: { id: 'rd-1', ...parsed } });
      }
      return jsonResponse({ success: true, data: [] });
    });
  });

  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it('supports two-step stack member selection, blocks duplicate mount, and submits stack_member_id', async () => {
    render(
      <RackManagementTab
        language="zh"
        t={(k) => k}
        dcimSection="racks"
        initialSubRoute={{ subView: 'rack-elevation', rackId: 'rack-1' }}
      />,
    );

    const mountBtn = await screen.findByRole('button', { name: /设备上架/ });
    fireEvent.click(mountBtn);

    // Logical asset CORE-SW must remain visible even though Member 1 is already in R01
    expect(await screen.findByText('堆叠 1/2 已上架')).toBeTruthy();
    fireEvent.click(screen.getByText('CORE-SW'));

    // Step 2 Physical Member Picker renders both placed M1 and unplaced M2
    expect(await screen.findByText(/第 2 步：选择要上架的物理成员/)).toBeTruthy();
    expect(screen.getByText(/已上架 R01 \/ U40/)).toBeTruthy();
    expect(screen.getByText('待上架')).toBeTruthy();

    const m1Radio = screen.getByRole('radio', { name: 'M1 · Master' }) as HTMLInputElement;
    const m2Radio = screen.getByRole('radio', { name: 'M2 · Standby' }) as HTMLInputElement;
    expect(m1Radio.disabled).toBe(true);
    expect(m2Radio.disabled).toBe(false);

    // Submit stays disabled until an unplaced physical member is chosen
    const submitBtn = screen.getByRole('button', { name: '确认安装' }) as HTMLButtonElement;
    expect(submitBtn.disabled).toBe(true);

    // Select unplaced Member 2
    fireEvent.click(m2Radio);
    expect(submitBtn.disabled).toBe(false);
    expect((screen.getByDisplayValue('CORE-SW / Member 2') as HTMLInputElement).value).toBe('CORE-SW / Member 2');

    // Submit and verify stack_member_id is sent to backend
    fireEvent.click(submitBtn);
    await waitFor(() => expect(postBodies).toHaveLength(1));
    expect(postBodies[0].url).toContain('/api/racks/rack-1/placements');
    expect(postBodies[0].body).toMatchObject({
      asset_id: 'asset-stack-1',
      stack_member_id: 'sm-2',
      name: 'CORE-SW / Member 2',
      serial_number: 'SN-M2',
    });
  });

  it('searches across racks by shared IP, jumps to target rack placement, shows peer navigation, and handles move/unmount', async () => {
    render(
      <RackManagementTab
        language="zh"
        t={(k) => k}
        dcimSection="racks"
        initialSubRoute={{ subView: 'rack-elevation', rackId: 'rack-1' }}
      />,
    );

    const searchInput = await screen.findByLabelText('全局搜索已上架设备或堆叠成员');
    fireEvent.change(searchInput, { target: { value: '10.1.1.1' } });

    const listbox = await screen.findByRole('listbox', { name: '机柜上架位置搜索结果' });
    expect(await within(listbox).findByText('R01 · U40')).toBeTruthy();
    expect(within(listbox).getByText('R02 · U38')).toBeTruthy();

    // Jump to Member 2 in R02
    fireEvent.click(within(listbox).getByText('R02 · U38'));

    // Drawer opens for Member 2 and displays "同组堆叠成员" peer card with Jump button to R01
    expect(await screen.findByLabelText('同组堆叠成员')).toBeTruthy();
    const peerCard = screen.getByLabelText('同组堆叠成员');
    expect(await within(peerCard).findByText(/SN: SN-M1 · R01 \/ U40/)).toBeTruthy();
    expect(within(peerCard).getByRole('button', { name: '跳转' })).toBeTruthy();

    // Cross-rack migration failure preserves original placement and displays backend conflict message
    patchShouldFail = true;
    fireEvent.click(screen.getByRole('button', { name: '跨柜迁移' }));
    fireEvent.change(screen.getByLabelText('目标机柜'), { target: { value: 'rack-1' } });
    fireEvent.click(screen.getByRole('button', { name: '确认迁移' }));

    expect(await screen.findByText('目标机柜 U38 已被占用')).toBeTruthy();
    expect(patchBodies[0].body).toMatchObject({
      rack_id: 'rack-1',
      stack_member_id: 'sm-2',
    });

    // Safe unmount confirmation explains logical device & other members are preserved
    fireEvent.click(screen.getByRole('button', { name: '设备下架' }));
    expect(
      await screen.findByText(/仅解除该物理成员的机柜安装位置，不会删除逻辑设备、其他堆叠成员或已配置的采集监控任务/),
    ).toBeTruthy();
  });

  it('keeps the opened rack detail when a room scope refresh omits it from the current summary page', async () => {
    roomCatalog = [
      { id: 'room-parent', site_id: 'site-1', location_type: 'building', code: 'B1', name: 'Building 1' },
      { id: 'room-child', site_id: 'site-1', parent_id: 'room-parent', location_type: 'server_room', code: 'R1', name: 'Room 1' },
    ];
    // The selected rack falls outside the refreshed page after narrowing the room scope.
    roomChildSummaryItems = [];

    render(
      <RackManagementTab
        language="zh"
        t={(k) => k}
        dcimSection="rooms"
        initialSubRoute={{ subView: 'room-detail', roomId: 'room-parent' }}
      />,
    );

    let rackCard: HTMLButtonElement | undefined;
    await waitFor(() => {
      rackCard = screen.getAllByRole('button').find((button) =>
        button.className.includes('w-[86px]') && button.textContent?.includes('R01'),
      ) as HTMLButtonElement | undefined;
      expect(rackCard).toBeTruthy();
    });
    fireEvent.click(rackCard!);

    expect(await screen.findByRole('heading', { name: /R01/ })).toBeTruthy();
    await waitFor(() => {
      expect(rackSummaryRequests.some((url) => url.includes('location_id=room-child'))).toBe(true);
    });
    await waitFor(() => expect(screen.getByRole('button', { name: '返回机房' })).toBeTruthy());
    expect(screen.getByRole('heading', { name: /R01/ })).toBeTruthy();
  });
});
