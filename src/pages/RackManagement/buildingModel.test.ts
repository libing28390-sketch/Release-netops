import { describe, expect, it } from 'vitest';
import { computeBuildingSceneBounds, shouldRenderFloorBadge } from './components/BuildingDigitalTwinView';
import {
  buildBuildingTwinModel,
  buildCampusTwinModel,
  canExplodeBuilding,
  listBuildingScopes,
  parseFloorOrder,
  resolveDefaultBuildingViewMode,
  type BuildingLocationInput,
  type CampusBuildingNode,
  type CampusZoneNode,
} from './buildingModel';
import type { RackSummary } from './types';
import { makeRackSummary } from '../../test/rackFixtures';

const makeRack = (overrides: Partial<RackSummary> & Pick<RackSummary, 'id' | 'name'>): RackSummary => makeRackSummary({
  datacenter: 'WH-DC-01', site_id: 'site-1', site_label: 'WH-DC-01', device_count: 2, front_used: 2,
  used_u: 10, available_u: 32, u_utilization_pct: 24, power_used_watts: 1500, power_utilization_pct: 25,
  monitored_device_count: 2, healthy_device_count: 2, health_status: 'healthy', data_quality_status: 'complete',
  ...overrides,
});
const loc = (id: string, location_type: BuildingLocationInput['location_type'], name: string, parent_id: string | null = null, site_id = 'site-1'): BuildingLocationInput => ({
  id, site_id, parent_id, location_type, name,
});

describe('buildingModel', () => {
  it('parses natural floor ordering including basements and Chinese floor names', () => {
    for (const [label, expected] of [['B2', -2], ['地下1层', -1], ['1F', 1], ['2楼', 2], ['10F', 10]] as const) {
      expect(parseFloorOrder(label)).toBe(expected);
    }
  });

  it('BLD-006: resolves default view mode and explode eligibility by floor count', () => {
    for (const [floors, mode, explodable] of [[0, 'cutaway', false], [1, 'cutaway', false], [2, 'overview', true], [5, 'overview', true]] as const) {
      expect(resolveDefaultBuildingViewMode(floors)).toBe(mode);
      expect(canExplodeBuilding(floors)).toBe(explodable);
    }
  });

  it('BLD-001/004/005: builds traceable spatial model with schematic honesty and per-rack layout', () => {
    const locations = [loc('b1', 'building', 'A栋数据楼'), loc('f2', 'floor', '2楼', 'b1'), loc('f1', 'floor', '1楼', 'b1'), loc('r1', 'server_room', '1F主设备间', 'f1'), loc('r2', 'server_room', '2F核心机房', 'f2'), loc('r3', 'telecom_closet', '2F弱电间', 'f2')];
    const racks = [
      makeRack({ id: 'rk-1', name: 'J-01', location_id: 'r1', used_u: 12, power_capacity_watts: 6000, power_used_watts: 2000 }),
      makeRack({ id: 'rk-2', name: 'J-02', location_id: 'r2', used_u: 30, power_capacity_watts: 8000, power_used_watts: 4200, offline_device_count: 1, health_status: 'offline' }),
      makeRack({ id: 'rk-3', name: 'J-03', location_id: 'r2', used_u: 6, power_capacity_watts: 6000, power_used_watts: 1100 }),
      makeRack({ id: 'rk-4', name: 'J-04', location_id: 'r2', used_u: 4, power_capacity_watts: 6000, power_used_watts: 900 }),
      makeRack({ id: 'rk-5', name: 'J-05', location_id: 'r2', used_u: 4, power_capacity_watts: 6000, power_used_watts: 800 }),
    ];
    const model = buildBuildingTwinModel({ locations, racks, selectedLocationId: 'r2', siteNameById: new Map([['site-1', 'WH-DC-01']]), zh: true });
    expect(model.siteId).toBe('site-1');
    expect(model.buildingId).toBe('b1');
    expect(model.layoutSource).toBe('schematic');
    expect(model.title).toBe('A栋数据楼');
    expect(model.floors.map((f) => f.label)).toEqual(['1楼', '2楼']);
    expect(model.floors[0].locationId).toBe('f1');
    expect(model.floors[1].locationId).toBe('f2');
    expect(model.floors[0].rooms).toHaveLength(1);
    expect(model.floors[1].rooms).toHaveLength(2);
    expect(model.floors[1].alerting).toBe(true);
    expect(model.totalRacks).toBe(5);
    expect(model.totalRatedPowerW).toBe(32000);
    expect(model.totalMeasuredPowerW).toBe(9000);
    expect(model.totalPowerW).toBe(9000);
    expect(model.alertRoomCount).toBe(1);
    const r2 = model.floors[1].rooms.find((r) => r.locationId === 'r2')!;
    expect(r2.layoutSource).toBe('schematic');
    expect(r2.rackNodes).toHaveLength(4);
    for (const rn of r2.rackNodes) {
      expect(rn.locationId).toBe('r2');
      expect(Math.abs(rn.x) + rn.width / 2).toBeLessThanOrEqual(r2.width / 2 + 0.01);
      expect(Math.abs(rn.z) + rn.depth / 2).toBeLessThanOrEqual(r2.depth / 2 + 0.01);
      expect(rn.rotationY === 0 || rn.rotationY === Math.PI).toBe(true);
    }
  });

  it('handles empty building and empty room honestly (null utilization/power, unknown health)', () => {
    const emptyModel = buildBuildingTwinModel({ locations: [loc('b-empty', 'building', '空楼', null, 'site-2')], racks: [], selectedLocationId: 'b-empty' });
    expect(emptyModel).toMatchObject({ siteId: 'site-2', buildingId: 'b-empty', layoutSource: 'schematic', uUtilizationPct: null, totalRatedPowerW: null, totalMeasuredPowerW: null, healthStatus: 'unknown' });
    expect(emptyModel.floors).toHaveLength(0);
    expect(resolveDefaultBuildingViewMode(emptyModel.floors.length)).toBe('cutaway');
    expect(canExplodeBuilding(emptyModel.floors.length)).toBe(false);
    const emptyRoomModel = buildBuildingTwinModel({ locations: [loc('r-empty', 'server_room', '待投产机房', null, 'site-2')], racks: [], selectedSiteId: 'site-2' });
    expect(emptyRoomModel.floors).toHaveLength(1);
    expect(emptyRoomModel.floors[0].rooms[0]).toMatchObject({ rackCount: 0, rackNodes: [], uUtilizationPct: null, ratedPowerW: null, measuredPowerW: null, healthStatus: 'unknown', alerting: false, layoutSource: 'schematic' });
  });

  it('BLD-011: enforces honest 5-state health semantics (empty != fault, unmonitored != normal, maintenance never masks critical)', () => {
    const locations = [loc('b1', 'building', '核心楼'), loc('f1', 'floor', '1F', 'b1'), loc('r-unmon', 'server_room', '未监控机房', 'f1'), loc('r-maint', 'server_room', '维护机房', 'f1'), loc('r-mixed', 'server_room', '混合故障机房', 'f1'), loc('r-ok', 'server_room', '健康机房', 'f1')];
    const racks = [
      makeRack({ id: 'rk-empty', name: 'E-01', location_id: 'r-unmon', device_count: 0, used_u: 0, health_status: 'empty', power_used_watts: 0 }),
      makeRack({ id: 'rk-unk', name: 'U-01', location_id: 'r-unmon', health_status: 'unknown', power_used_watts: 0 }),
      makeRack({ id: 'rk-m1', name: 'M-01', location_id: 'r-maint', status: 'maintenance', health_status: 'unknown', power_used_watts: 0 }),
      makeRack({ id: 'rk-m2', name: 'M-02', location_id: 'r-mixed', status: 'maintenance', health_status: 'unknown' }),
      makeRack({ id: 'rk-c1', name: 'C-01', location_id: 'r-mixed', offline_device_count: 2, health_status: 'offline' }),
      makeRack({ id: 'rk-ok', name: 'OK-01', location_id: 'r-ok' }),
    ];
    const model = buildBuildingTwinModel({ locations, racks, selectedLocationId: 'b1' });
    const byId = new Map(model.floors[0].rooms.map((r) => [r.locationId, r]));
    expect(byId.get('r-unmon')!).toMatchObject({ healthStatus: 'unknown', alerting: false });
    expect(byId.get('r-maint')!).toMatchObject({ healthStatus: 'maintenance', alerting: false });
    expect(byId.get('r-mixed')!).toMatchObject({ healthStatus: 'critical', alerting: true });
    expect(byId.get('r-ok')!.healthStatus).toBe('normal');
    expect(model.healthStatus).toBe('critical');
  });

  it('BLD-011: distinguishes rated vs measured power and 0% vs null U utilization', () => {
    const model = buildBuildingTwinModel({
      locations: [loc('r-rated-only', 'server_room', '仅额定功耗机房'), loc('r-zero-u', 'server_room', '零容量机房')],
      racks: [
        makeRack({ id: 'rk-rated', name: 'R-01', location_id: 'r-rated-only', used_u: 0, total_u: 42, power_capacity_watts: 5000, power_used_watts: 0, health_status: 'unknown' }),
        makeRack({ id: 'rk-zero', name: 'Z-01', location_id: 'r-zero-u', used_u: 0, total_u: 0, power_capacity_watts: 0, power_used_watts: 0, health_status: 'unknown' }),
      ],
      selectedSiteId: 'site-1',
    });
    const byLoc = new Map(model.floors[0].rooms.map((r) => [r.locationId, r]));
    expect(byLoc.get('r-rated-only')!).toMatchObject({ ratedPowerW: 5000, measuredPowerW: null, powerW: 0, uUtilizationPct: 0 });
    expect(byLoc.get('r-zero-u')!).toMatchObject({ ratedPowerW: null, measuredPowerW: null, uUtilizationPct: null });
  });

  it('BLD-012: benchmarks 100-rack and 1,000-rack building model builds', () => {
    const runBenchmark = (rackCount: number) => {
      const locations = [loc('b-bench', 'building', '压测数据楼', null, 'site-bench')];
      const roomIds: string[] = [];
      for (let f = 1; f <= 5; f++) {
        locations.push(loc(`fl-${f}`, 'floor', `${f}F`, 'b-bench', 'site-bench'));
        for (let rm = 1; rm <= 4; rm++) {
          const rid = `rm-${f}-${rm}`;
          roomIds.push(rid);
          locations.push(loc(rid, 'server_room', `${f}F-机房${rm}`, `fl-${f}`, 'site-bench'));
        }
      }
      const racks = Array.from({ length: rackCount }, (_, i) => makeRack({
        id: `rk-bench-${i}`, name: `R-${String(i + 1).padStart(4, '0')}`, row: `Row-${(i % 4) + 1}`,
        location_id: roomIds[i % roomIds.length], site_id: 'site-bench', used_u: (i * 7) % 42,
        power_capacity_watts: 6000, power_used_watts: 1200 + (i % 5) * 400,
        health_status: i % 50 === 0 ? 'offline' : i % 10 === 0 ? 'unknown' : 'healthy', offline_device_count: i % 50 === 0 ? 1 : 0,
      }));
      const t0 = performance.now();
      return { model: buildBuildingTwinModel({ locations, racks, selectedLocationId: 'b-bench' }), elapsedMs: performance.now() - t0 };
    };
    const bench100 = runBenchmark(100);
    const bench1000 = runBenchmark(1000);
    console.log(`[buildingModel benchmark] 100-rack: ${bench100.elapsedMs.toFixed(2)}ms | 1000-rack: ${bench1000.elapsedMs.toFixed(2)}ms`);
    expect(bench100.model.totalRacks).toBe(100);
    expect(bench100.model.floors).toHaveLength(5);
    expect(bench100.elapsedMs).toBeLessThan(200);
    expect(bench1000.model.totalRacks).toBe(1000);
    expect(bench1000.model.floors).toHaveLength(5);
    expect(bench1000.model.floors.reduce((s, f) => s + f.rooms.reduce((rs, r) => rs + r.rackNodes.length, 0), 0)).toBe(1000);
    expect(bench1000.elapsedMs).toBeLessThan(500);
  });

  it('merges direct building-level orphan rooms into existing 1F instead of duplicating 1F', () => {
    const model = buildBuildingTwinModel({
      locations: [loc('b-1', 'building', '冲突测试楼'), loc('f-1', 'floor', '1F', 'b-1'), loc('f-2', 'floor', '2F', 'b-1'), loc('rm-direct', 'server_room', '直属机房', 'b-1')],
      racks: [makeRack({ id: 'rk-1', name: 'R-01', location_id: 'rm-direct' })],
      selectedLocationId: 'b-1',
    });
    expect(model.floors.map((f) => f.label)).toEqual(['1F', '2F']);
    expect(model.floors[0].rackCount).toBe(1);
    expect(model.floors[0].rooms).toHaveLength(1);
    expect(model.floors[0].rooms[0].name).toBe('直属机房');
  });
});

function aabbGap(
  a: { x: number; z: number; width: number; depth: number },
  b: { x: number; z: number; width: number; depth: number },
): { gapX: number; gapZ: number; overlaps: boolean } {
  const gapX = Math.abs(a.x - b.x) - (a.width + b.width) / 2;
  const gapZ = Math.abs(a.z - b.z) - (a.depth + b.depth) / 2;
  return { gapX, gapZ, overlaps: gapX < 0 && gapZ < 0 };
}

function assertStrictCampusSpacing(zones: CampusZoneNode[], buildings: CampusBuildingNode[]) {
  // Zero zone overlap & >= 16m avenue gap between adjacent zone pads
  for (let i = 0; i < zones.length; i++) {
    for (let j = i + 1; j < zones.length; j++) {
      const { gapX, overlaps } = aabbGap(zones[i], zones[j]);
      expect(overlaps).toBe(false);
      expect(gapX).toBeGreaterThanOrEqual(16);
    }
  }
  // Zero building overlap across entire campus & >= 10m gap within the same zone
  for (let i = 0; i < buildings.length; i++) {
    for (let j = i + 1; j < buildings.length; j++) {
      const a = buildings[i];
      const b = buildings[j];
      const { gapX, gapZ, overlaps } = aabbGap(a, b);
      expect(overlaps).toBe(false);
      const sep = Math.max(gapX, gapZ);
      if (a.siteId === b.siteId) {
        expect(sep).toBeGreaterThanOrEqual(10);
      } else {
        expect(gapX).toBeGreaterThanOrEqual(16);
      }
    }
  }
  // Every building stays strictly inside its zone pad
  const zoneBySite = new Map(zones.map((z) => [z.siteId, z]));
  for (const b of buildings) {
    const z = zoneBySite.get(b.siteId)!;
    expect(z).toBeDefined();
    expect(Math.abs(b.x - z.x) + b.width / 2).toBeLessThanOrEqual(z.width / 2 + 1e-6);
    expect(Math.abs(b.z - z.z) + b.depth / 2).toBeLessThanOrEqual(z.depth / 2 + 1e-6);
  }
}

describe('buildCampusTwinModel', () => {
  it('groups 6 buildings across 3 sites into deterministic non-overlapping zones matching listBuildingScopes IDs', () => {
    const locations: BuildingLocationInput[] = [
      // Site C (2 buildings)
      { ...loc('b-c2', 'building', '武汉B栋', null, 'site-c'), code: 'WH-B' },
      loc('f-c2-1', 'floor', '1F', 'b-c2', 'site-c'),
      loc('rm-c2-1', 'server_room', '机房C2', 'f-c2-1', 'site-c'),
      { ...loc('b-c1', 'building', '武汉A栋', null, 'site-c'), code: 'WH-A' },
      loc('f-c1-1', 'floor', '1F', 'b-c1', 'site-c'),
      loc('f-c1-2', 'floor', '2F', 'b-c1', 'site-c'),
      loc('rm-c1-1', 'server_room', '机房C1', 'f-c1-1', 'site-c'),
      // Site A (2 buildings)
      { ...loc('b-a2', 'building', '北京2号楼', null, 'site-a'), code: 'BJ-02' },
      loc('f-a2-1', 'floor', '1F', 'b-a2', 'site-a'),
      loc('rm-a2-1', 'server_room', '机房A2', 'f-a2-1', 'site-a'),
      { ...loc('b-a1', 'building', '北京1号楼', null, 'site-a'), code: 'BJ-01' },
      loc('f-a1-1', 'floor', '1F', 'b-a1', 'site-a'),
      loc('f-a1-2', 'floor', '2F', 'b-a1', 'site-a'),
      loc('f-a1-3', 'floor', '3F', 'b-a1', 'site-a'),
      loc('rm-a1-1', 'server_room', '机房A1-1', 'f-a1-1', 'site-a'),
      loc('rm-a1-2', 'server_room', '机房A1-2', 'f-a1-2', 'site-a'),
      // Site B (2 buildings)
      { ...loc('b-b1', 'building', '上海主楼', null, 'site-b'), code: 'SH-01' },
      loc('f-b1-1', 'floor', '1F', 'b-b1', 'site-b'),
      loc('rm-b1-1', 'server_room', '机房B1', 'f-b1-1', 'site-b'),
      { ...loc('b-b2', 'building', '上海辅楼', null, 'site-b'), code: 'SH-02' },
      loc('f-b2-1', 'floor', '1F', 'b-b2', 'site-b'),
      loc('rm-b2-1', 'server_room', '机房B2', 'f-b2-1', 'site-b'),
    ];
    const racks: RackSummary[] = [
      makeRack({ id: 'rk-a1', name: 'A1-01', site_id: 'site-a', location_id: 'rm-a1-1', used_u: 21, total_u: 42, device_count: 5, power_capacity_watts: 6000, power_used_watts: 2400 }),
      makeRack({ id: 'rk-a2', name: 'A1-02', site_id: 'site-a', location_id: 'rm-a1-2', used_u: 10, total_u: 42, device_count: 3, power_capacity_watts: 6000, power_used_watts: 1600, offline_device_count: 1, health_status: 'offline' }),
      makeRack({ id: 'rk-b1', name: 'B1-01', site_id: 'site-b', location_id: 'rm-b1-1', used_u: 12, total_u: 42, device_count: 4, power_capacity_watts: 5000, power_used_watts: 1200, health_status: 'partial' }),
      makeRack({ id: 'rk-c1', name: 'C1-01', site_id: 'site-c', location_id: 'rm-c1-1', used_u: 0, total_u: 42, device_count: 0, power_capacity_watts: 4000, power_used_watts: 0, status: 'maintenance', health_status: 'unknown' }),
    ];
    const siteNameById = new Map([
      ['site-a', '北京核心园区'],
      ['site-b', '上海容灾园区'],
      ['site-c', '武汉研发园区'],
    ]);

    const model = buildCampusTwinModel({ locations, racks, siteNameById, zh: true });
    const scopes = listBuildingScopes({ locations, racks, siteNameById, zh: true });

    expect(model.layoutSource).toBe('schematic');
    expect(model.zones).toHaveLength(3);
    expect(model.buildings).toHaveLength(6);
    expect(model.totalBuildings).toBe(6);
    expect(model.totalFloors).toBe(9);
    expect(model.totalRooms).toBe(7);
    expect(model.totalRacks).toBe(4);
    expect(model.totalDevices).toBe(12);
    expect(model.totalUsedU).toBe(43);
    expect(model.totalTotalU).toBe(168);
    expect(model.totalPowerW).toBe(5200);
    expect(model.healthStatus).toBe('critical');
    expect(model.maxHeight).toBeCloseTo(3 * 3.2, 3);

    // 1:1 scope ID parity with listBuildingScopes
    expect(new Set(model.buildings.map((b) => b.id))).toEqual(new Set(scopes.map((s) => s.id)));

    // Deterministic zone order (sorted by siteName) and building order inside each zone (by code)
    expect(model.zones.map((z) => z.siteId)).toEqual(['site-a', 'site-b', 'site-c']);
    expect(model.zones[0].buildingIds).toEqual(['bldg:b-a1', 'bldg:b-a2']);
    expect(model.zones[1].buildingIds).toEqual(['bldg:b-b1', 'bldg:b-b2']);
    expect(model.zones[2].buildingIds).toEqual(['bldg:b-c1', 'bldg:b-c2']);

    // Centered around x = 0
    const leftEdge = Math.min(...model.zones.map((z) => z.x - z.width / 2));
    const rightEdge = Math.max(...model.zones.map((z) => z.x + z.width / 2));
    expect(leftEdge + rightEdge).toBeCloseTo(0, 2);

    // Detailed aggregation check per building
    const bA1 = model.buildings.find((b) => b.id === 'bldg:b-a1')!;
    expect(bA1).toMatchObject({
      buildingId: 'b-a1',
      siteId: 'site-a',
      code: 'BJ-01',
      floorCount: 3,
      roomCount: 2,
      rackCount: 2,
      deviceCount: 8,
      usedU: 31,
      totalU: 84,
      uUtilizationPct: 36.9,
      ratedPowerW: 12000,
      measuredPowerW: 4000,
      powerW: 4000,
      offlineCount: 1,
      healthStatus: 'critical',
      alerting: true,
      height: 9.6,
    });
    const bB1 = model.buildings.find((b) => b.id === 'bldg:b-b1')!;
    expect(bB1).toMatchObject({ healthStatus: 'warning', alerting: true });
    const bC1 = model.buildings.find((b) => b.id === 'bldg:b-c1')!;
    expect(bC1).toMatchObject({ healthStatus: 'maintenance', alerting: false, ratedPowerW: 4000, measuredPowerW: null, powerW: 0, uUtilizationPct: 0 });
    const bC2 = model.buildings.find((b) => b.id === 'bldg:b-c2')!;
    expect(bC2).toMatchObject({ healthStatus: 'unknown', alerting: false, uUtilizationPct: null, ratedPowerW: null, measuredPowerW: null, powerW: 0 });

    assertStrictCampusSpacing(model.zones, model.buildings);
  });

  it('lays out a single-site multi-building ceil(sqrt(n)) grid with zero AABB overlap and clamped footprints', () => {
    const locations: BuildingLocationInput[] = [];
    const racks: RackSummary[] = [];
    for (let i = 1; i <= 5; i++) {
      const bid = `b-${i}`;
      locations.push({ ...loc(bid, 'building', `数据楼-${i}`, null, 'site-only'), code: `DC-0${i}` });
      for (let f = 1; f <= i; f++) {
        locations.push(loc(`f-${i}-${f}`, 'floor', `${f}F`, bid, 'site-only'));
      }
      for (let rm = 1; rm <= i * 2; rm++) {
        const rid = `rm-${i}-${rm}`;
        locations.push(loc(rid, 'server_room', `机房${rm}`, `f-${i}-1`, 'site-only'));
      }
      for (let r = 0; r < i * 10; r++) {
        racks.push(makeRack({ id: `rk-${i}-${r}`, name: `R-${i}-${r}`, site_id: 'site-only', location_id: `rm-${i}-${(r % (i * 2)) + 1}` }));
      }
    }

    const model = buildCampusTwinModel({
      locations,
      racks,
      selectedSiteId: 'site-only',
      siteNameById: new Map([['site-only', '单园区总部']]),
    });

    expect(model.zones).toHaveLength(1);
    expect(model.zones[0].x).toBe(0);
    expect(model.zones[0].z).toBe(0);
    expect(model.buildings).toHaveLength(5);
    // ceil(sqrt(5)) = 3 columns -> 2 distinct Z rows
    const distinctRows = new Set(model.buildings.map((b) => b.z));
    expect(distinctRows.size).toBe(2);
    for (const b of model.buildings) {
      expect(b.width).toBeGreaterThanOrEqual(10);
      expect(b.width).toBeLessThanOrEqual(20);
      expect(b.depth).toBeGreaterThanOrEqual(8);
      expect(b.depth).toBeLessThanOrEqual(16);
      expect(b.height).toBeCloseTo(Math.max(1, b.floorCount) * 3.2, 3);
    }
    assertStrictCampusSpacing(model.zones, model.buildings);
  });

  it('handles empty campus, single building, and site-level fallback without explicit building nodes', () => {
    const empty = buildCampusTwinModel({ locations: [], racks: [], zh: false });
    expect(empty).toMatchObject({
      layoutSource: 'schematic',
      zones: [],
      buildings: [],
      totalBuildings: 0,
      totalFloors: 0,
      totalRooms: 0,
      totalRacks: 0,
      totalDevices: 0,
      totalUsedU: 0,
      totalTotalU: 0,
      totalPowerW: 0,
      campusWidth: 0,
      campusDepth: 0,
      maxHeight: 0,
      healthStatus: 'unknown',
    });

    const single = buildCampusTwinModel({
      locations: [loc('b-solo', 'building', '独栋数据楼', null, 'site-solo')],
      racks: [],
      siteNameById: new Map([['site-solo', '独栋站点']]),
    });
    expect(single.zones).toHaveLength(1);
    expect(single.buildings).toHaveLength(1);
    expect(single.buildings[0]).toMatchObject({
      id: 'bldg:b-solo',
      buildingId: 'b-solo',
      x: 0,
      z: 0,
      floorCount: 1,
      roomCount: 0,
      rackCount: 0,
      height: 3.2,
      healthStatus: 'unknown',
    });

    const siteFallback = buildCampusTwinModel({
      locations: [loc('rm-orphan', 'server_room', '独立机房', null, 'site-fb')],
      racks: [makeRack({ id: 'rk-fb', name: 'FB-01', site_id: 'site-fb', location_id: 'rm-orphan', used_u: 8, total_u: 42 })],
      siteNameById: new Map([['site-fb', '分支站点']]),
    });
    expect(siteFallback.buildings).toHaveLength(1);
    expect(siteFallback.buildings[0]).toMatchObject({
      id: 'site:site-fb',
      buildingId: null,
      siteId: 'site-fb',
      name: '分支站点',
      floorCount: 1,
      roomCount: 1,
      rackCount: 1,
      usedU: 8,
      totalU: 42,
      healthStatus: 'normal',
    });
  });

  it('builds a 50-building 1,000-rack campus in O(locations + racks) with strict non-overlapping layout', () => {
    const locations: BuildingLocationInput[] = [];
    const roomIds: Array<{ rid: string; siteId: string }> = [];
    for (let b = 0; b < 50; b++) {
      const siteId = `site-${b % 5}`;
      const bid = `b-${b}`;
      locations.push({ ...loc(bid, 'building', `Building ${b}`, null, siteId), code: `B-${String(b).padStart(2, '0')}` });
      locations.push(loc(`f-${b}-1`, 'floor', '1F', bid, siteId));
      locations.push(loc(`f-${b}-2`, 'floor', '2F', bid, siteId));
      const rid = `rm-${b}`;
      locations.push(loc(rid, 'server_room', `Room ${b}`, `f-${b}-1`, siteId));
      roomIds.push({ rid, siteId });
    }
    const racks = Array.from({ length: 1000 }, (_, i) => {
      const target = roomIds[i % roomIds.length];
      return makeRack({
        id: `rk-campus-${i}`,
        name: `R-${i}`,
        site_id: target.siteId,
        location_id: target.rid,
        used_u: (i * 3) % 42,
        total_u: 42,
        device_count: 2,
        power_used_watts: 1000,
        health_status: i === 0 ? 'offline' : 'healthy',
        offline_device_count: i === 0 ? 1 : 0,
      });
    });

    const t0 = performance.now();
    const model = buildCampusTwinModel({ locations, racks });
    const elapsedMs = performance.now() - t0;

    expect(model.totalBuildings).toBe(50);
    expect(model.totalRacks).toBe(1000);
    expect(model.zones).toHaveLength(5);
    expect(model.healthStatus).toBe('critical');
    expect(elapsedMs).toBeLessThan(50);
    assertStrictCampusSpacing(model.zones, model.buildings);
  });

  it('scales building fog, lighting, ground plane, and camera far cleanly from 3F to 32F', () => {
    const b3 = computeBuildingSceneBounds(3, 14, 10, 'overview');
    const b7 = computeBuildingSceneBounds(7, 14, 10, 'overview');
    const b32 = computeBuildingSceneBounds(32, 14, 10, 'overview');
    const b32Exp = computeBuildingSceneBounds(32, 14, 10, 'exploded');

    for (const b of [b3, b7, b32, b32Exp]) {
      expect(b.fogNear).toBeGreaterThan(b.approxFrameDist * 2);
      expect(b.fogFar).toBeGreaterThan(b.fogNear * 2);
      expect(b.cameraFar).toBeGreaterThan(b.fogFar);
      expect(b.keyLightPos[1]).toBeGreaterThan(b.buildingHeight);
      expect(b.groundSize).toBeGreaterThan(b.fogFar);
    }
    expect(b7.fogNear).toBeGreaterThan(b3.fogNear);
    expect(b32.fogNear).toBeGreaterThan(b7.fogNear);
    expect(b32Exp.buildingHeight).toBeGreaterThan(b32.buildingHeight);
    expect(b32Exp.fogNear).toBeGreaterThan(b32.fogNear);
  });

  it('shows all floor badges up to 12F and milestone badges on 32F without dropping key floors', () => {
    for (let i = 0; i < 7; i++) {
      expect(shouldRenderFloorBadge(i, 7, false, false, 'overview')).toBe(true);
    }
    const visible32 = Array.from({ length: 32 }, (_, i) =>
      shouldRenderFloorBadge(i, 32, false, false, 'overview'),
    );
    expect(visible32[0]).toBe(true);
    expect(visible32[31]).toBe(true);
    const shownCount = visible32.filter(Boolean).length;
    expect(shownCount).toBeGreaterThanOrEqual(8);
    expect(shownCount).toBeLessThanOrEqual(12);
    expect(shouldRenderFloorBadge(13, 32, true, false, 'overview')).toBe(true);
    expect(shouldRenderFloorBadge(13, 32, false, true, 'overview')).toBe(true);
    expect(shouldRenderFloorBadge(13, 32, false, false, 'exploded')).toBe(true);
    expect(shouldRenderFloorBadge(0, 1, false, false, 'overview')).toBe(false);
  });
});
