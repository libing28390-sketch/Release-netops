import { describe, expect, it } from 'vitest';
import {
  buildBuildingTwinModel,
  canExplodeBuilding,
  parseFloorOrder,
  resolveDefaultBuildingViewMode,
  type BuildingLocationInput,
} from './buildingModel';
import type { RackSummary } from './types';

function makeRack(
  overrides: Partial<RackSummary> & Pick<RackSummary, 'id' | 'name'>,
): RackSummary {
  return {
    datacenter: 'WH-DC-01',
    site_id: 'site-1',
    site_label: 'WH-DC-01',
    room: '',
    row: '',
    total_u: 42,
    description: '',
    status: 'active',
    created_at: '',
    updated_at: '',
    device_count: 2,
    front_used: 2,
    rear_used: 0,
    used_u: 10,
    available_u: 32,
    u_utilization_pct: 24,
    power_used_watts: 1500,
    power_utilization_pct: 25,
    monitored_device_count: 2,
    healthy_device_count: 2,
    offline_device_count: 0,
    unknown_monitoring_device_count: 0,
    unlinked_asset_count: 0,
    unmonitored_device_count: 0,
    invalid_device_count: 0,
    health_status: 'healthy',
    data_quality_status: 'complete',
    ...overrides,
  };
}

describe('buildingModel', () => {
  it('parses natural floor ordering including basements and Chinese floor names', () => {
    expect(parseFloorOrder('B2')).toBe(-2);
    expect(parseFloorOrder('地下1层')).toBe(-1);
    expect(parseFloorOrder('1F')).toBe(1);
    expect(parseFloorOrder('2楼')).toBe(2);
    expect(parseFloorOrder('10F')).toBe(10);
  });

  it('BLD-006: resolves default view mode and explode eligibility by floor count', () => {
    expect(resolveDefaultBuildingViewMode(0)).toBe('cutaway');
    expect(resolveDefaultBuildingViewMode(1)).toBe('cutaway');
    expect(canExplodeBuilding(0)).toBe(false);
    expect(canExplodeBuilding(1)).toBe(false);

    expect(resolveDefaultBuildingViewMode(2)).toBe('overview');
    expect(resolveDefaultBuildingViewMode(5)).toBe('overview');
    expect(canExplodeBuilding(2)).toBe(true);
    expect(canExplodeBuilding(5)).toBe(true);
  });

  it('BLD-001/004/005: builds traceable spatial model with schematic honesty and per-rack layout', () => {
    const locations: BuildingLocationInput[] = [
      { id: 'b1', site_id: 'site-1', parent_id: null, location_type: 'building', name: 'A栋数据楼' },
      { id: 'f2', site_id: 'site-1', parent_id: 'b1', location_type: 'floor', name: '2楼' },
      { id: 'f1', site_id: 'site-1', parent_id: 'b1', location_type: 'floor', name: '1楼' },
      { id: 'r1', site_id: 'site-1', parent_id: 'f1', location_type: 'server_room', name: '1F主设备间' },
      { id: 'r2', site_id: 'site-1', parent_id: 'f2', location_type: 'server_room', name: '2F核心机房' },
      { id: 'r3', site_id: 'site-1', parent_id: 'f2', location_type: 'telecom_closet', name: '2F弱电间' },
    ];
    const racks = [
      makeRack({ id: 'rk-1', name: 'J-01', location_id: 'r1', used_u: 12, power_capacity_watts: 6000, power_used_watts: 2000 }),
      makeRack({ id: 'rk-2', name: 'J-02', location_id: 'r2', used_u: 30, power_capacity_watts: 8000, power_used_watts: 4200, offline_device_count: 1, health_status: 'offline' }),
      makeRack({ id: 'rk-3', name: 'J-03', location_id: 'r2', used_u: 6, power_capacity_watts: 6000, power_used_watts: 1100 }),
      makeRack({ id: 'rk-4', name: 'J-04', location_id: 'r2', used_u: 4, power_capacity_watts: 6000, power_used_watts: 900 }),
      makeRack({ id: 'rk-5', name: 'J-05', location_id: 'r2', used_u: 4, power_capacity_watts: 6000, power_used_watts: 800 }),
    ];

    const model = buildBuildingTwinModel({
      locations,
      racks,
      selectedLocationId: 'r2',
      siteNameById: new Map([['site-1', 'WH-DC-01']]),
      zh: true,
    });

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

    // Every room carries layoutSource and packed rackNodes staying within room bounds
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
    const emptyModel = buildBuildingTwinModel({
      locations: [
        { id: 'b-empty', site_id: 'site-2', parent_id: null, location_type: 'building', name: '空楼' },
      ],
      racks: [],
      selectedLocationId: 'b-empty',
    });

    expect(emptyModel.siteId).toBe('site-2');
    expect(emptyModel.buildingId).toBe('b-empty');
    expect(emptyModel.floors).toHaveLength(0);
    expect(emptyModel.layoutSource).toBe('schematic');
    expect(emptyModel.uUtilizationPct).toBeNull();
    expect(emptyModel.totalRatedPowerW).toBeNull();
    expect(emptyModel.totalMeasuredPowerW).toBeNull();
    expect(emptyModel.healthStatus).toBe('unknown');
    expect(resolveDefaultBuildingViewMode(emptyModel.floors.length)).toBe('cutaway');
    expect(canExplodeBuilding(emptyModel.floors.length)).toBe(false);

    const emptyRoomModel = buildBuildingTwinModel({
      locations: [
        { id: 'r-empty', site_id: 'site-2', parent_id: null, location_type: 'server_room', name: '待投产机房' },
      ],
      racks: [],
      selectedSiteId: 'site-2',
    });
    expect(emptyRoomModel.floors).toHaveLength(1);
    const room = emptyRoomModel.floors[0].rooms[0];
    expect(room.rackCount).toBe(0);
    expect(room.rackNodes).toEqual([]);
    expect(room.uUtilizationPct).toBeNull();
    expect(room.ratedPowerW).toBeNull();
    expect(room.measuredPowerW).toBeNull();
    expect(room.healthStatus).toBe('unknown');
    expect(room.alerting).toBe(false);
    expect(room.layoutSource).toBe('schematic');
  });

  it('BLD-011: enforces honest 5-state health semantics (empty != fault, unmonitored != normal, maintenance never masks critical)', () => {
    const locations: BuildingLocationInput[] = [
      { id: 'b1', site_id: 'site-1', parent_id: null, location_type: 'building', name: '核心楼' },
      { id: 'f1', site_id: 'site-1', parent_id: 'b1', location_type: 'floor', name: '1F' },
      { id: 'r-unmon', site_id: 'site-1', parent_id: 'f1', location_type: 'server_room', name: '未监控机房' },
      { id: 'r-maint', site_id: 'site-1', parent_id: 'f1', location_type: 'server_room', name: '维护机房' },
      { id: 'r-mixed', site_id: 'site-1', parent_id: 'f1', location_type: 'server_room', name: '混合故障机房' },
      { id: 'r-ok', site_id: 'site-1', parent_id: 'f1', location_type: 'server_room', name: '健康机房' },
    ];
    const racks = [
      makeRack({ id: 'rk-empty', name: 'E-01', location_id: 'r-unmon', device_count: 0, used_u: 0, health_status: 'empty', power_used_watts: 0 }),
      makeRack({ id: 'rk-unk', name: 'U-01', location_id: 'r-unmon', health_status: 'unknown', power_used_watts: 0 }),
      makeRack({ id: 'rk-m1', name: 'M-01', location_id: 'r-maint', status: 'maintenance', health_status: 'unknown', power_used_watts: 0 }),
      makeRack({ id: 'rk-m2', name: 'M-02', location_id: 'r-mixed', status: 'maintenance', health_status: 'unknown' }),
      makeRack({ id: 'rk-c1', name: 'C-01', location_id: 'r-mixed', offline_device_count: 2, health_status: 'offline' }),
      makeRack({ id: 'rk-ok', name: 'OK-01', location_id: 'r-ok', health_status: 'healthy' }),
    ];

    const model = buildBuildingTwinModel({ locations, racks, selectedLocationId: 'b1' });
    const roomsById = new Map(model.floors[0].rooms.map((r) => [r.locationId, r]));

    expect(roomsById.get('r-unmon')!.healthStatus).toBe('unknown');
    expect(roomsById.get('r-unmon')!.alerting).toBe(false);
    expect(roomsById.get('r-maint')!.healthStatus).toBe('maintenance');
    expect(roomsById.get('r-maint')!.alerting).toBe(false);
    expect(roomsById.get('r-mixed')!.healthStatus).toBe('critical');
    expect(roomsById.get('r-mixed')!.alerting).toBe(true);
    expect(roomsById.get('r-ok')!.healthStatus).toBe('normal');
    expect(model.healthStatus).toBe('critical');
  });

  it('BLD-011: distinguishes rated vs measured power and 0% vs null U utilization', () => {
    const locations: BuildingLocationInput[] = [
      { id: 'r-rated-only', site_id: 'site-1', parent_id: null, location_type: 'server_room', name: '仅额定功耗机房' },
      { id: 'r-zero-u', site_id: 'site-1', parent_id: null, location_type: 'server_room', name: '零容量机房' },
    ];
    const racks = [
      makeRack({
        id: 'rk-rated',
        name: 'R-01',
        location_id: 'r-rated-only',
        used_u: 0,
        total_u: 42,
        power_capacity_watts: 5000,
        power_used_watts: 0,
        health_status: 'unknown',
      }),
      makeRack({
        id: 'rk-zero',
        name: 'Z-01',
        location_id: 'r-zero-u',
        used_u: 0,
        total_u: 0,
        power_capacity_watts: 0,
        power_used_watts: 0,
        health_status: 'unknown',
      }),
    ];

    const model = buildBuildingTwinModel({ locations, racks, selectedSiteId: 'site-1' });
    const byLoc = new Map(model.floors[0].rooms.map((r) => [r.locationId, r]));

    const ratedRoom = byLoc.get('r-rated-only')!;
    expect(ratedRoom.ratedPowerW).toBe(5000);
    expect(ratedRoom.measuredPowerW).toBeNull();
    expect(ratedRoom.powerW).toBe(0);
    expect(ratedRoom.uUtilizationPct).toBe(0); // 0/42U is 0%, not null

    const zeroRoom = byLoc.get('r-zero-u')!;
    expect(zeroRoom.ratedPowerW).toBeNull();
    expect(zeroRoom.measuredPowerW).toBeNull();
    expect(zeroRoom.uUtilizationPct).toBeNull(); // totalU === 0 is null (N/A)
  });

  it('BLD-012: benchmarks 100-rack and 1,000-rack building model builds', () => {
    const runBenchmark = (rackCount: number) => {
      const floorCount = 5;
      const roomsPerFloor = 4;
      const locations: BuildingLocationInput[] = [
        { id: 'b-bench', site_id: 'site-bench', parent_id: null, location_type: 'building', name: '压测数据楼' },
      ];
      const roomIds: string[] = [];
      for (let f = 1; f <= floorCount; f++) {
        const fid = `fl-${f}`;
        locations.push({ id: fid, site_id: 'site-bench', parent_id: 'b-bench', location_type: 'floor', name: `${f}F` });
        for (let rm = 1; rm <= roomsPerFloor; rm++) {
          const rid = `rm-${f}-${rm}`;
          roomIds.push(rid);
          locations.push({ id: rid, site_id: 'site-bench', parent_id: fid, location_type: 'server_room', name: `${f}F-机房${rm}` });
        }
      }
      const racks: RackSummary[] = Array.from({ length: rackCount }, (_, i) =>
        makeRack({
          id: `rk-bench-${i}`,
          name: `R-${String(i + 1).padStart(4, '0')}`,
          row: `Row-${(i % 4) + 1}`,
          location_id: roomIds[i % roomIds.length],
          site_id: 'site-bench',
          used_u: (i * 7) % 42,
          total_u: 42,
          power_capacity_watts: 6000,
          power_used_watts: 1200 + (i % 5) * 400,
          health_status: i % 50 === 0 ? 'offline' : i % 10 === 0 ? 'unknown' : 'healthy',
          offline_device_count: i % 50 === 0 ? 1 : 0,
        }),
      );

      const t0 = performance.now();
      const model = buildBuildingTwinModel({
        locations,
        racks,
        selectedLocationId: 'b-bench',
      });
      const elapsedMs = performance.now() - t0;
      return { model, elapsedMs };
    };

    const bench100 = runBenchmark(100);
    const bench1000 = runBenchmark(1000);

    console.log(
      `[buildingModel benchmark] 100-rack: ${bench100.elapsedMs.toFixed(2)}ms | 1000-rack: ${bench1000.elapsedMs.toFixed(2)}ms`,
    );

    expect(bench100.model.totalRacks).toBe(100);
    expect(bench100.model.floors).toHaveLength(5);
    expect(bench100.elapsedMs).toBeLessThan(200);

    expect(bench1000.model.totalRacks).toBe(1000);
    expect(bench1000.model.floors).toHaveLength(5);
    expect(bench1000.model.floors.reduce((s, f) => s + f.rooms.reduce((rs, r) => rs + r.rackNodes.length, 0), 0)).toBe(1000);
    expect(bench1000.elapsedMs).toBeLessThan(500);
  });

  it('merges direct building-level orphan rooms into existing 1F instead of duplicating 1F', () => {
    const locations: BuildingLocationInput[] = [
      { id: 'b-1', site_id: 'site-1', parent_id: null, location_type: 'building', name: '冲突测试楼' },
      { id: 'f-1', site_id: 'site-1', parent_id: 'b-1', location_type: 'floor', name: '1F' },
      { id: 'f-2', site_id: 'site-1', parent_id: 'b-1', location_type: 'floor', name: '2F' },
      { id: 'rm-direct', site_id: 'site-1', parent_id: 'b-1', location_type: 'server_room', name: '直属机房' },
    ];
    const racks: RackSummary[] = [
      makeRack({ id: 'rk-1', name: 'R-01', location_id: 'rm-direct', site_id: 'site-1' }),
    ];

    const model = buildBuildingTwinModel({ locations, racks, selectedLocationId: 'b-1' });
    const floorLabels = model.floors.map((f) => f.label);
    expect(floorLabels).toEqual(['1F', '2F']);
    expect(model.floors[0].rackCount).toBe(1);
    expect(model.floors[0].rooms).toHaveLength(1);
    expect(model.floors[0].rooms[0].name).toBe('直属机房');
  });
});
