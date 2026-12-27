// @vitest-environment jsdom
import React from 'react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react';
import { AssetDetailDrawer } from './components/AssetDetailDrawer';
import { formatAssetExportValue } from './exportUtils';
import StackMembersModal, { parseStackMemberCsv } from './StackMembersModal';
import type { Asset } from './types';

const jsonRes = (body: unknown, status = 200) =>
  new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });

const baseAsset = (overrides: Partial<Asset> = {}): Asset => ({
  id: 'ast-1',
  asset_type: 'network_device',
  asset_tag: 'NET-001',
  serial_number: '',
  vendor: 'Huawei',
  model: 'S6850',
  hostname: 'SW-CORE-1',
  site_id: 'site-1',
  site_name: 'HQ',
  rack: 'R01',
  rack_unit: '12',
  management_ip: '10.0.0.1',
  business_ip: '',
  device_role: 'core',
  vlan: '',
  uplink_switch: '',
  uplink_port: '',
  status: 'active',
  lifecycle_status: 'production',
  purchase_date: '',
  warranty_expiry: '',
  department: 'IT',
  notes: '',
  platform: '',
  connection_method: 'ssh',
  username: 'admin',
  snmp_community: '',
  snmp_port: '161',
  created_at: '2026-01-01T00:00:00Z',
  updated_at: '2026-01-02T00:00:00Z',
  ...overrides,
});

describe('AssetDetailDrawer', () => {
  beforeEach(() => {
    localStorage.setItem('netops_token', 'test-token');
  });

  afterEach(() => {
    cleanup();
    localStorage.removeItem('netops_token');
    vi.unstubAllGlobals();
  });

  it('renders drawerAsset immediately, fetches detail with stack_members, and refetches on refreshKey', async () => {
    let callCount = 0;
    const fetchMock = vi.fn(async (input: RequestInfo | URL) => {
      callCount += 1;
      expect(String(input)).toBe('/api/assets/ast%2F1');
      return jsonRes({
        id: 'ast/1',
        hostname: callCount === 1 ? 'SW-CORE-LIVE' : 'SW-CORE-REFRESHED',
        stack_members: [
          {
            id: 'sm-1',
            asset_id: 'ast/1',
            member_number: 1,
            role: 'master',
            serial_number: 'SN-M1',
            physical_asset_tag: 'PHY-M1',
            model: 'S6850',
            u_height: 1,
            status: 'active',
            presence_status: 'present',
            identity_status: 'confirmed',
            is_placed: true,
            placement_id: 'pl-1',
            rack_id: 'rk-1',
            rack_name: 'R01',
            start_u: 40,
            position: 'front',
          },
        ],
      });
    });
    vi.stubGlobal('fetch', fetchMock);

    const summary = baseAsset({ id: 'ast/1', hostname: 'SW-CORE-SUMMARY' });
    const { rerender } = render(
      <AssetDetailDrawer isOpen drawerAsset={summary} language="zh" onClose={vi.fn()} refreshKey={0} />,
    );

    expect(screen.getByText('SW-CORE-SUMMARY')).toBeTruthy();
    expect(await screen.findByText('SW-CORE-LIVE')).toBeTruthy();
    expect(screen.getByText('堆叠物理成员')).toBeTruthy();
    expect(screen.getByText(/M1 · Master/)).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledTimes(1);

    rerender(
      <AssetDetailDrawer isOpen drawerAsset={summary} language="zh" onClose={vi.fn()} refreshKey={1} />,
    );
    expect(await screen.findByText('SW-CORE-REFRESHED')).toBeTruthy();
    expect(fetchMock).toHaveBeenCalledTimes(2);
  });

  it('aborts in-flight fetch on asset switch and drawer close', async () => {
    const signals: AbortSignal[] = [];
    const fetchMock = vi.fn((_input: RequestInfo | URL, init?: RequestInit) => {
      if (init?.signal) signals.push(init.signal);
      return new Promise<Response>((_resolve, reject) => {
        init?.signal?.addEventListener('abort', () => {
          const err = new Error('Aborted');
          err.name = 'AbortError';
          reject(err);
        });
      });
    });
    vi.stubGlobal('fetch', fetchMock);

    const assetA = baseAsset({ id: 'ast-a', hostname: 'SW-A' });
    const assetB = baseAsset({ id: 'ast-b', hostname: 'SW-B' });
    const { rerender } = render(
      <AssetDetailDrawer isOpen drawerAsset={assetA} language="en" onClose={vi.fn()} />,
    );

    await waitFor(() => expect(signals).toHaveLength(1));
    expect(signals[0].aborted).toBe(false);

    rerender(<AssetDetailDrawer isOpen drawerAsset={assetB} language="en" onClose={vi.fn()} />);
    await waitFor(() => expect(signals).toHaveLength(2));
    expect(signals[0].aborted).toBe(true);
    expect(signals[1].aborted).toBe(false);

    rerender(<AssetDetailDrawer isOpen={false} drawerAsset={assetB} language="en" onClose={vi.fn()} />);
    await waitFor(() => expect(signals[1].aborted).toBe(true));
  });

  it('falls back gracefully to drawerAsset when detail fetch fails', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonRes({ detail: 'boom' }, 500)));

    const summary = baseAsset({ id: 'ast-err', hostname: 'SW-FALLBACK' });
    render(<AssetDetailDrawer isOpen drawerAsset={summary} language="zh" onClose={vi.fn()} />);

    expect(screen.getByText('SW-FALLBACK')).toBeTruthy();
    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(1));
    expect(screen.getByText('SW-FALLBACK')).toBeTruthy();
  });
});

describe('exportUtils formatAssetExportValue', () => {
  it.each([
    ['', '—'],
    ['12', 'U12'],
    ['12-13', 'U12-13'],
    ['U37', 'U37'],
    ['UU15', 'U15'],
    ['U37-U38', 'U37-U38'],
    ['front', 'front'],
    ['2处: WXTJY-08F-42U/U37, WXTJY-08F-42U/U34', '2处: WXTJY-08F-42U/U37, WXTJY-08F-42U/U34'],
  ])('formats rack_unit %j as %j', (rackUnit, expected) => {
    expect(formatAssetExportValue(baseAsset({ rack_unit: rackUnit }), 'rack_unit', 'zh')).toBe(expected);
  });

  it('formats status including unmonitored without misclassifying as pending', () => {
    expect(formatAssetExportValue(baseAsset({ online_status: 'unmonitored', status: 'maintenance' }), 'status', 'zh')).toBe('未监控');
    expect(formatAssetExportValue(baseAsset({ online_status: 'unmonitored', status: 'maintenance' }), 'status', 'en')).toBe('Unmonitored');
    expect(formatAssetExportValue(baseAsset({ online_status: 'online' }), 'status', 'zh')).toBe('在线');
    expect(formatAssetExportValue(baseAsset({ online_status: 'offline' }), 'status', 'en')).toBe('Offline');
    expect(formatAssetExportValue(baseAsset({ online_status: 'pending' }), 'status', 'zh')).toBe('待确认');
  });

  it('formats serial_number from scalar field or chassis_members fallback', () => {
    expect(formatAssetExportValue(baseAsset({ serial_number: 'SN-SCALAR' }), 'serial_number', 'zh')).toBe('SN-SCALAR');
    expect(formatAssetExportValue(baseAsset({
      serial_number: '',
      chassis_members: [
        { entity_index: 1, serial_number: 'SN-CH-1', entity_name: 'Chassis 1', entity_description: '', model: 'S6850', collected_at: '' },
      ],
    }), 'serial_number', 'zh')).toBe('SN-CH-1');
    expect(formatAssetExportValue(baseAsset({
      serial_number: '   ',
      chassis_members: [
        { entity_index: 1, serial_number: 'SN-CH-1', entity_name: 'Chassis 1', entity_description: '', model: 'S6850', collected_at: '' },
        { entity_index: 2, serial_number: 'SN-CH-1', entity_name: 'Chassis 1 dup', entity_description: '', model: 'S6850', collected_at: '' },
        { entity_index: 3, serial_number: 'SN-CH-2', entity_name: 'Chassis 2', entity_description: '', model: 'S6850', collected_at: '' },
        { entity_index: 4, serial_number: ' ', entity_name: 'Blank', entity_description: '', model: 'S6850', collected_at: '' },
      ],
    }), 'serial_number', 'zh')).toBe('SN-CH-1 / SN-CH-2');
    expect(formatAssetExportValue(baseAsset({ serial_number: '', chassis_members: [] }), 'serial_number', 'zh')).toBe('—');
  });
});

describe('StackMembersModal monitoring gate and CSV parsing', () => {
  beforeEach(() => {
    localStorage.setItem('netops_token', 'test-token');
  });

  afterEach(() => {
    cleanup();
    localStorage.removeItem('netops_token');
    vi.unstubAllGlobals();
  });

  it('hides SNMP reconcile button when monitoringAllowed is false', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonRes({ items: [] })));

    render(
      <StackMembersModal
        mode="members"
        asset={{ id: 'ast-1', asset_tag: 'AST-STACK-1', hostname: 'SW-CORE-1' }}
        language="zh"
        monitoringAllowed={false}
        onClose={vi.fn()}
      />,
    );

    await waitFor(() => expect(globalThis.fetch).toHaveBeenCalledTimes(1));
    expect(screen.queryByRole('button', { name: 'SNMP 对账' })).toBeNull();
  });

  it('parses quoted commas, escaped quotes, BOM, and avoids NaN on non-integer numeric columns', () => {
    const csv = [
      '\uFEFFstack_asset_tag,member_number,physical_asset_tag,serial_number,model,rack_name,u_start,u_height,notes',
      'SW-STACK,1,PHY-1,SN-1,S6850,R01,40,2,"Master, ""top"" rack"',
      'SW-STACK,abc,PHY-2,SN-2,S6850,R01,12.5,,',
    ].join('\r\n');

    const rows = parseStackMemberCsv(csv);
    expect(rows).toEqual([
      {
        row_number: 2,
        stack_asset_tag: 'SW-STACK',
        member_number: 1,
        physical_asset_tag: 'PHY-1',
        serial_number: 'SN-1',
        model: 'S6850',
        rack_name: 'R01',
        u_start: 40,
        u_height: 2,
        notes: 'Master, "top" rack',
      },
      {
        row_number: 3,
        stack_asset_tag: 'SW-STACK',
        member_number: 'abc',
        physical_asset_tag: 'PHY-2',
        serial_number: 'SN-2',
        model: 'S6850',
        rack_name: 'R01',
        u_start: '12.5',
        u_height: undefined,
        notes: '',
      },
    ]);
    expect(Number.isNaN(rows[1].member_number)).toBe(false);
    expect(JSON.stringify(rows[1])).toContain('"member_number":"abc"');
  });

  it('resets file input value after loading a CSV file so re-uploading the same file fires onChange', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => jsonRes({ items: [] })));

    const { container } = render(
      <StackMembersModal mode="import" language="zh" onClose={vi.fn()} />,
    );
    const input = container.querySelector('input[type="file"]') as HTMLInputElement;
    expect(input).toBeTruthy();
    const file = new File(
      ['\uFEFFstack_asset_tag,member_number\nSW-1,1'],
      'members.csv',
      { type: 'text/csv' },
    );
    Object.defineProperty(file, 'text', {
      value: () => Promise.resolve('\uFEFFstack_asset_tag,member_number\nSW-1,1'),
    });
    Object.defineProperty(input, 'files', { value: [file], configurable: true });
    const valueSetter = vi.fn();
    let storedValue = 'C:\\fakepath\\members.csv';
    Object.defineProperty(input, 'value', {
      get: () => storedValue,
      set: (v: string) => {
        valueSetter(v);
        storedValue = v;
      },
      configurable: true,
    });

    fireEvent.change(input);

    expect(valueSetter).toHaveBeenCalledWith('');
    expect(input.value).toBe('');
    await waitFor(() => {
      expect((screen.getByRole('textbox', { name: '堆叠成员 CSV 内容' }) as HTMLTextAreaElement).value).toBe('stack_asset_tag,member_number\nSW-1,1');
    });
  });
});
