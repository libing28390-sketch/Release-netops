import { describe, expect, it } from 'vitest';
import { buildBuildingTwinModel, canExplodeBuilding, parseFloorOrder, resolveDefaultBuildingViewMode, type BuildingLocationInput } from './buildingModel';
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
