import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import * as realXLSX from 'xlsx';

const writeFileMock = vi.fn();
vi.mock('xlsx', async () => {
  const actual = await vi.importActual<typeof import('xlsx')>('xlsx');
  return {
    ...actual,
    writeFile: (...args: Parameters<typeof actual.writeFile>) => writeFileMock(...args),
  };
});

import { exportRacksWorkbook, parseAndPreviewRackImport } from './rackWorkbookIO';
import type { RackSummary, RackType } from './types';

function makeCsvFile(bytesOrText: string | Uint8Array, name = 'racks.csv'): File {
  const bytes = typeof bytesOrText === 'string' ? new TextEncoder().encode(bytesOrText) : bytesOrText;
  const copy = new Uint8Array(bytes.byteLength);
  copy.set(bytes);
  return {
    name,
    type: 'text/csv',
    arrayBuffer: async () => copy.buffer,
  } as unknown as File;
}

const rackTypes: RackType[] = [
  { id: 'rt-42', name: '标准42柜', total_u: 42, width_mm: 600, depth_mm: 1000, max_weight_kg: 1000, power_capacity_watts: 8000, allow_front_rear_mount: true },
];

describe('rackWorkbookIO import/export', () => {
  const originalFetch = globalThis.fetch;

  beforeEach(() => {
    vi.restoreAllMocks();
  });

  afterEach(() => {
    globalThis.fetch = originalFetch;
  });

  function mockDryRunEcho() {
    const captured: any[] = [];
    globalThis.fetch = vi.fn(async (_url, init) => {
      const body = JSON.parse(String(init?.body || '{}'));
      captured.push(body);
      return new Response(
        JSON.stringify({
          success: true,
          data: (body.racks || []).map((r: any) => ({
            row: r.excel_row,
            name: r.name,
            site_name: r.site_id || 'Default',
            location_path: [r.building, r.floor, r.room].filter(Boolean).join(' / '),
            created_spaces: [],
          })),
        }),
        { status: 200, headers: { 'Content-Type': 'application/json' } },
      );
    }) as typeof fetch;
    return captured;
  }

  it('decodes UTF-8 CSV with and without BOM cleanly and parses exported fields', async () => {
    const captured = mockDryRunEcho();
    const bomCsv = '\uFEFF机柜名称*,机柜编码,机柜类型,站点,所属楼栋,所属楼层,所属机房/空间,总U位,宽度(mm),深度(mm),最大承重(kg),最大功率(W),允许正反面,状态\n'
      + '核心柜-01,RK-001,标准42柜,WH-DC-02,A栋,2F,主控机房,42.0,600,1000,1200,8000,是,在用\n';
    const res = await parseAndPreviewRackImport({
      file: makeCsvFile(bomCsv),
      zh: true,
      rackTypes,
      rackTypesLoaded: true,
      loadRackTypes: async () => rackTypes,
      onPreviewStage: vi.fn(),
    });
    expect(res.rows).toHaveLength(1);
    expect(captured[0].dry_run).toBe(true);
    expect(captured[0].racks[0]).toMatchObject({
      name: '核心柜-01',
      rack_code: 'RK-001',
      rack_type_id: 'rt-42',
      site_id: 'WH-DC-02',
      building: 'A栋',
      floor: '2F',
      room: '主控机房',
      total_u: 42,
      width_mm: 600,
      depth_mm: 1000,
      max_weight_kg: 1200,
      power_capacity_watts: 8000,
      allow_front_rear_mount: true,
      status: 'active',
    });

    // UTF-8 without BOM
    const noBomCsv = bomCsv.slice(1);
    const res2 = await parseAndPreviewRackImport({
      file: makeCsvFile(noBomCsv),
      zh: true,
      rackTypes,
      rackTypesLoaded: true,
      loadRackTypes: async () => rackTypes,
      onPreviewStage: vi.fn(),
    });
    expect(res2.racks[0].name).toBe('核心柜-01');
  });

  it('rejects unrecognized headers and missing required name column', async () => {
    await expect(
      parseAndPreviewRackImport({
        file: makeCsvFile('foo,bar\n1,2\n'),
        zh: true,
        rackTypes,
        rackTypesLoaded: true,
        loadRackTypes: async () => rackTypes,
        onPreviewStage: vi.fn(),
      }),
    ).rejects.toThrow('未识别到有效的机柜列头');

    await expect(
      parseAndPreviewRackImport({
        file: makeCsvFile('站点,总U位\nWH-DC-02,42\n'),
        zh: true,
        rackTypes,
        rackTypesLoaded: true,
        loadRackTypes: async () => rackTypes,
        onPreviewStage: vi.fn(),
      }),
    ).rejects.toThrow('缺少必填列');
  });

  it('rejects invalid booleans, status, out-of-range numbers, and duplicate names in the same site', async () => {
    await expect(
      parseAndPreviewRackImport({
        file: makeCsvFile('机柜名称*,站点,允许正反面\nR1,WH-DC-02,maybe\n'),
        zh: true,
        rackTypes,
        rackTypesLoaded: true,
        loadRackTypes: async () => rackTypes,
        onPreviewStage: vi.fn(),
      }),
    ).rejects.toThrow('允许正反面');

    await expect(
      parseAndPreviewRackImport({
        file: makeCsvFile('机柜名称*,站点,状态\nR1,WH-DC-02,broken\n'),
        zh: true,
        rackTypes,
        rackTypesLoaded: true,
        loadRackTypes: async () => rackTypes,
        onPreviewStage: vi.fn(),
      }),
    ).rejects.toThrow('状态');

    await expect(
      parseAndPreviewRackImport({
        file: makeCsvFile('机柜名称*,站点,总U位,宽度(mm),最大功率(W)\nR1,WH-DC-02,65,0,-100\n'),
        zh: true,
        rackTypes,
        rackTypesLoaded: true,
        loadRackTypes: async () => rackTypes,
        onPreviewStage: vi.fn(),
      }),
    ).rejects.toThrow(/1–60.*1–5000.*0–1000000/);

    await expect(
      parseAndPreviewRackImport({
        file: makeCsvFile('机柜名称*,站点\nR1,WH-DC-02\nr1,wh-dc-02\n'),
        zh: true,
        rackTypes,
        rackTypesLoaded: true,
        loadRackTypes: async () => rackTypes,
        onPreviewStage: vi.fn(),
      }),
    ).rejects.toThrow('重复');
  });

  it('exports a workbook whose first sheet round-trips cleanly back into import preview', async () => {
    const captured = mockDryRunEcho();
    let savedBuffer: ArrayBuffer | null = null;
    writeFileMock.mockImplementation((wb) => {
      savedBuffer = realXLSX.write(wb, { type: 'array', bookType: 'xlsx' }) as ArrayBuffer;
    });
    const sample: RackSummary[] = [
      {
        id: 'r-1',
        name: 'J-01',
        rack_code: 'RACK_001',
        rack_type_id: 'rt-42',
        datacenter: 'WH-DC-02',
        site_id: 'site-1',
        site_code: 'WH-DC-02',
        site_name: 'WH-DC-02',
        site_label: 'WH-DC-02',
        location_id: 'loc-room',
        floor: '2F',
        room: '主控机房',
        row: 'A排',
        total_u: 42,
        used_u: 5,
        available_u: 37,
        u_utilization_pct: 11.9,
        device_count: 3,
        front_used: 5,
        rear_used: 0,
        power_used_watts: 600,
        power_capacity_watts: 8000,
        power_utilization_pct: 7.5,
        width_mm: 600,
        depth_mm: 1000,
        max_weight_kg: 1000,
        allow_front_rear_mount: true,
        mount_form: 'floor_standing',
        ip_rating: 'IP20',
        cooling_zone: '冷通道',
        status: 'active',
        description: '',
        remarks: '测试备注',
        created_at: '',
        updated_at: '',
        monitored_device_count: 3,
        healthy_device_count: 3,
        offline_device_count: 0,
        unknown_monitoring_device_count: 0,
        unlinked_asset_count: 0,
        unmonitored_device_count: 0,
        invalid_device_count: 0,
        health_status: 'healthy',
        data_quality_status: 'complete',
      },
    ];
    const locMap = new Map([
      ['loc-b', { id: 'loc-b', site_id: 'site-1', parent_id: null, location_type: 'building', name: 'A栋' }],
      ['loc-f', { id: 'loc-f', site_id: 'site-1', parent_id: 'loc-b', location_type: 'floor', name: '2F' }],
      ['loc-room', { id: 'loc-room', site_id: 'site-1', parent_id: 'loc-f', location_type: 'server_room', name: '主控机房' }],
    ]);
    const siteMap = new Map([['site-1', { id: 'site-1', site_code: 'WH-DC-02', site_name: 'WH-DC-02' }]]);

    const count = await exportRacksWorkbook({ zh: true, racks: sample, locationById: locMap, siteById: siteMap, rackTypes });
    expect(count).toBe(1);
    expect(writeFileMock).toHaveBeenCalledTimes(1);
    expect(savedBuffer).not.toBeNull();

    const exportedWb = realXLSX.read(new Uint8Array(savedBuffer!), { type: 'array' });
    expect(exportedWb.SheetNames).toEqual(['机柜清单', '机柜容量统计']);
    const summarySheet = realXLSX.utils.sheet_to_json<Record<string, unknown>>(exportedWb.Sheets['机柜容量统计']);
    expect(summarySheet[0]).toMatchObject({ '总U': 42, '已用': 5, '剩余': 37 });

    await parseAndPreviewRackImport({
      file: { name: 'racks.xlsx', type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', arrayBuffer: async () => savedBuffer! } as unknown as File,
      zh: true,
      rackTypes,
      rackTypesLoaded: true,
      loadRackTypes: async () => rackTypes,
      onPreviewStage: vi.fn(),
    });
    expect(captured[0].racks[0]).toMatchObject({
      name: 'J-01',
      rack_code: 'RACK_001',
      rack_type_id: 'rt-42',
      site_id: 'WH-DC-02',
      building: 'A栋',
      floor: '2F',
      room: '主控机房',
      total_u: 42,
      width_mm: 600,
      depth_mm: 1000,
      max_weight_kg: 1000,
      power_capacity_watts: 8000,
      allow_front_rear_mount: true,
      status: 'active',
    });
  });
});
