import { describe, expect, it } from 'vitest';
import { RackSummary } from '../types';
import {
  buildDataCenterRoomModel, buildRackFleetLayout, computeRackPowerMetrics, computeRackThermalMetrics,
  extractRoomSpatialCheckItems, plan2DToWorld3D, validateRoomSpatialIntegrity, world3DToPlan2D,
  type PlanPose2D, type RoomCoordinateOrigin, type RoomSpatialCheckItem,
} from './fleetLayout';

import { makeRackSummary } from '../../../test/rackFixtures';

const makeRack = (index: number, extra: Partial<RackSummary> = {}): RackSummary => makeRackSummary({
  id: `rack-${index}`, name: `R-${String(index).padStart(3, '0')}`,
  floor: `${Math.floor(index / 100) + 1}F`, room: `Room-${Math.floor(index / 50) + 1}`,
  row: String.fromCharCode(65 + (Math.floor(index / 20) % 20)),
  created_at: '2026-08-28T00:00:00Z', updated_at: '2026-08-28T00:00:00Z',
  site_label: index % 2 === 0 ? 'DC-A' : 'DC-B', device_count: 8, front_used: 8, used_u: 8,
  available_u: 34, u_utilization_pct: 19, power_used_watts: 800, power_utilization_pct: 20,
  monitored_device_count: 8, healthy_device_count: 8, health_status: 'healthy',
  data_quality_status: 'complete', ...extra,
});
const makeCheckItem = (id: string, label: string, kind: RoomSpatialCheckItem['kind'], entitySource: RoomSpatialCheckItem['entitySource'], position: [number, number, number], width: number, height: number, depth: number, extra: Partial<RoomSpatialCheckItem> = {}): RoomSpatialCheckItem => ({
  id, label, kind, entitySource, position, width, height, depth, ...extra,
});

describe('buildRackFleetLayout', () => {
  it('creates deterministic inferred positions grouped by CMDB hierarchy', () => {
    const placements = buildRackFleetLayout([makeRack(2), makeRack(0), makeRack(1)]);
    expect(placements).toHaveLength(3);
    expect(placements.every(item => item.inferred)).toBe(true);
    expect(placements.map(item => item.instanceIndex)).toEqual([0, 1, 2]);
    expect(new Set(placements.map(item => item.position.join(','))).size).toBe(3);
    expect(placements[0].groupLabel).toContain('DC-A');
  });

  it.each([50, 100, 500])('builds %i summary instances within the lightweight layout budget', (size) => {
    const racks = Array.from({ length: size }, (_, index) => makeRack(index));
    const startedAt = performance.now();
    const placements = buildRackFleetLayout(racks);
    expect(placements).toHaveLength(size);
    expect(new Set(placements.map(item => item.rack.id)).size).toBe(size);
    expect(performance.now() - startedAt).toBeLessThan(1000);
  });

  it('derives complete datacenter room infrastructure (trays, CRAC, PDF, UPS) from placements', () => {
    const room = buildDataCenterRoomModel(buildRackFleetLayout([0, 1, 2, 20, 21].map(i => makeRack(i))));
    expect(room.rows.length).toBeGreaterThanOrEqual(2);
    expect(room.cracUnits.length).toBeGreaterThanOrEqual(room.rows.length + 2);
    expect(room.pdfCabinets).toHaveLength(room.rows.length);
    expect(room.upsUnits).toHaveLength(2);
    expect(room.odfUnits.length).toBeGreaterThanOrEqual(1);
    expect(room.zones.some(z => z.kind === 'odf')).toBe(true);
    expect(room.zones.some(z => z.kind === 'core_network')).toBe(true);
    expect(room.trays.some(t => t.kind === 'fiber')).toBe(true);
    expect(room.trays.some(t => t.kind === 'power')).toBe(true);
    expect(room.totals.rackCount).toBe(5);
    expect(room.totals.totalPowerKw).toBeCloseTo(4, 1);
  });

  it('computes distinct power and thermal metrics for active vs empty racks', () => {
    const emptyRack = makeRack(1, { power_used_watts: 0, power_utilization_pct: null });
    const activeRack = makeRack(2, { power_used_watts: 1800, power_utilization_pct: null });
    const hotRack = makeRack(3, { power_used_watts: 4800, power_utilization_pct: 80 });
    expect(computeRackPowerMetrics(emptyRack).tier).toBe('idle');
    expect(computeRackPowerMetrics(activeRack).utilizationPct).toBe(30);
    expect(computeRackPowerMetrics(hotRack).tier).toBe('critical');
    expect(computeRackThermalMetrics(emptyRack).tier).toBe('cold');
    expect(computeRackThermalMetrics(activeRack).exhaustC).toBeGreaterThan(30);
    expect(computeRackThermalMetrics(activeRack).tier).toBe('warm');
    expect(computeRackThermalMetrics(hotRack).tier).toBe('critical');
  });

  it('aligns IT rows, KEBOS UPS, CRAC-W, and ODF into GB 50174-2017 parallel rows with >=300mm tray separation', () => {
    const room = buildDataCenterRoomModel(buildRackFleetLayout([0, 2, 20, 22].map(i => makeRack(i))));
    const row0 = room.rows[0].placements;
    expect(Math.abs(row0[1].position[0] - row0[0].position[0])).toBeCloseTo(0.84, 2);
    expect(room.rows[0].facing).toBe(1);
    expect(room.rows[1].facing).toBe(-1);
    expect(room.coldAisles).toHaveLength(1);
    expect(room.coldAisles[0].width).toBeCloseTo(1.2, 2);
    expect(room.upsUnits.every(u => u.rotationY === 0 && u.label.includes('KEBOS'))).toBe(true);
    expect(room.batteryUnits).toHaveLength(2);
    expect(room.batteryUnits.every(b => b.rotationY === 0 && b.label.includes('BATT'))).toBe(true);
    expect(room.odfUnits.every(o => o.rotationY === 0)).toBe(true);
    const frontZ = (u: { position: [number, number, number]; depth: number }) => u.position[2] + u.depth / 2;
    const upsFrontZ = frontZ(room.upsUnits[0]);
    expect(frontZ(room.batteryUnits[0])).toBeCloseTo(upsFrontZ, 2);
    expect(frontZ(room.odfUnits[0])).toBeCloseTo(upsFrontZ, 2);
    const fiberY = room.trays.find(t => t.kind === 'fiber')!.start[1];
    const powerY = room.trays.find(t => t.kind === 'power')!.start[1];
    expect(fiberY - powerY).toBeGreaterThanOrEqual(0.3);
    const inRowCracs = room.cracUnits.filter(c => c.cracRole === 'inrow');
    expect(inRowCracs.length).toBeGreaterThanOrEqual(2);
    expect(room.cracUnits.filter(c => c.cracRole === 'perimeter').length).toBeGreaterThanOrEqual(2);
    expect(inRowCracs.every(c => c.position[1] + c.height / 2 < powerY)).toBe(true);
  });

  it('binds real CMDB ODF frames into the 3D ODF bank while keeping flush Z-datum alignment', () => {
    const room = buildDataCenterRoomModel(buildRackFleetLayout([makeRack(0), makeRack(2)]), [{
      id: 'odf-cmdb-1', frame_code: 'WH-ODF-01', name: 'ODF-01 核心光配', vendor: 'Huawei', model: 'GPX147-576',
      site_label: 'WH-DC-01', room: 'A1机房', tray_count: 12, ports_per_tray: 48, total_cores: 576,
      occupied_cores: 24, reserved_cores: 4, fault_cores: 0, utilization_pct: 4.2, connector_type: 'LC/UPC', fiber_mode: 'mixed',
      trays: [{ id: 't1', tray_no: 1, tray_code: 'A01', label: '核心上联', port_count: 48, fiber_mode: 'OS2', occupied_count: 24, reserved_count: 4, fault_count: 0 }],
    }]);
    expect(room.odfUnits).toHaveLength(1);
    expect(room.odfUnits[0].id).toBe('odf-cmdb-1');
    expect(room.odfUnits[0].isPlaceholder).toBe(false);
    expect(room.odfUnits[0].odfFrame?.occupied_cores).toBe(24);
    expect(room.odfUnits[0].sublabel).toContain('24/576芯');
    expect(room.odfUnits[0].position[2] + room.odfUnits[0].depth / 2).toBeCloseTo(room.upsUnits[0].position[2] + room.upsUnits[0].depth / 2, 2);
  });

  it('builds a collision-free GB 50174 Dual-Pod hall for 100 racks with external spines and scaled UPS/CRAC', () => {
    const racks100 = Array.from({ length: 100 }, (_, i) => makeRack(i * 2, {
      id: `rack-100-${i}`, name: i < 20 ? `CORE-${i}` : i < 64 ? `SRV-${i}` : i < 82 ? `FW-${i}` : `GEN-${i}`,
      site_label: 'DC-A', row: String.fromCharCode(65 + Math.floor(i / 10)), power_used_watts: 2600,
    }));
    const placements = buildRackFleetLayout(racks100);
    const room = buildDataCenterRoomModel(placements);
    expect(placements).toHaveLength(100);
    const leftRows = room.rows.filter(r => r.podSide === 'left');
    const rightRows = room.rows.filter(r => r.podSide === 'right');
    expect(leftRows.length).toBeGreaterThanOrEqual(4);
    expect(rightRows.length).toBeGreaterThanOrEqual(4);
    expect(Math.min(...rightRows.map(r => r.xMin)) - Math.max(...leftRows.map(r => r.xMax))).toBeGreaterThanOrEqual(1.75);
    expect(room.rows.every(r => r.spanX <= 15.0)).toBe(true);
    const boxes = [
      ...placements.map(p => ({ minX: p.position[0] - 0.41, maxX: p.position[0] + 0.41, minZ: p.position[2] - 0.48, maxZ: p.position[2] + 0.48 })),
      ...[...room.cracUnits, ...room.pdfCabinets, ...room.upsUnits, ...room.batteryUnits, ...room.odfUnits].map(u => ({
        minX: u.position[0] - u.width / 2, maxX: u.position[0] + u.width / 2,
        minZ: u.position[2] - u.depth / 2, maxZ: u.position[2] + u.depth / 2,
      })),
    ];
    for (let i = 0; i < boxes.length; i++) {
      for (let j = i + 1; j < boxes.length; j++) {
        const ox = Math.min(boxes[i].maxX, boxes[j].maxX) - Math.max(boxes[i].minX, boxes[j].minX);
        const oz = Math.min(boxes[i].maxZ, boxes[j].maxZ) - Math.max(boxes[i].minZ, boxes[j].minZ);
        expect(ox > 0.005 && oz > 0.005).toBe(false);
      }
    }
    room.coldAisles.forEach(a => {
      boxes.forEach(b => {
        const ox = Math.min(a.centerX + a.spanX / 2, b.maxX) - Math.max(a.centerX - a.spanX / 2, b.minX);
        const oz = Math.min(a.z + a.width / 2, b.maxZ) - Math.max(a.z - a.width / 2, b.minZ);
        expect(ox > 0.02 && oz > 0.02).toBe(false);
      });
    });
    expect(room.trays.find(t => t.id === 'tray-fiber-spine')!.start[0]).toBeGreaterThan(Math.max(...room.rows.map(r => r.xMax)));
    expect(room.trays.find(t => t.id === 'tray-power-spine')!.start[0]).toBeLessThan(Math.min(...room.rows.map(r => r.xMin)));
    expect(room.upsUnits.length).toBeGreaterThanOrEqual(3);
    expect(room.cracUnits.filter(c => c.cracRole === 'perimeter').length).toBeGreaterThanOrEqual(4);
  });

  it('ROOM-002: round-trips 2D meter <-> 3D world coordinates with exact origin, rotation, and center/bottom anchors', () => {
    const origin: RoomCoordinateOrigin = { originX_m: 2.5, originY_m: -1.5, width_m: 16, depth_m: 12, ceilingY_m: 4.25 };
    const samples: PlanPose2D[] = [
      { x_m: 10.5, y_m: 4.5, z_m: 0, width_m: 0.8, depth_m: 1.0, height_m: 2.0, rotation_deg: 0 },
      { x_m: 4.2, y_m: 8.75, z_m: 1.2, width_m: 0.6, depth_m: 0.9, height_m: 1.8, rotation_deg: 90 },
      { x_m: 15.0, y_m: 1.25, z_m: 0, width_m: 0.82, depth_m: 0.96, height_m: 2.0, rotation_deg: 180 },
      { x_m: 6.1, y_m: 3.3, z_m: 0.4, width_m: 1.1, depth_m: 0.7, height_m: 2.2, rotation_deg: -45 },
    ];
    for (const pose of samples) {
      for (const anchor of ['center', 'bottom'] as const) {
        const w3d = plan2DToWorld3D(pose, origin, anchor);
        expect(w3d.anchor).toBe(anchor);
        expect(w3d.position[1]).toBeCloseTo(anchor === 'center' ? pose.z_m + pose.height_m / 2 : pose.z_m, 9);
        expect(w3d.rotationY_rad).toBeCloseTo(-(pose.rotation_deg * Math.PI) / 180, 9);
        const back = world3DToPlan2D(w3d, origin);
        for (const key of ['x_m', 'y_m', 'z_m', 'width_m', 'depth_m', 'height_m', 'rotation_deg'] as const) {
          expect(back[key]).toBeCloseTo(pose[key], 9);
        }
      }
    }
    expect(() => plan2DToWorld3D({ ...samples[0], width_m: 0 }, origin)).toThrow(RangeError);
  });

  it('ROOM-006: validates out-of-bounds, footprint/wall/column/tray collisions while permitting vertical stacking & exceptions', () => {
    const bounds = { minX: -6, maxX: 6, minZ: -5, maxZ: 5, floorY: 0, ceilingY: 4.25 };
    const cleanReport = validateRoomSpatialIntegrity([
      makeCheckItem('r1', 'R-01', 'rack', 'cmdb_asset', [0, 1.0, 0], 0.8, 2.0, 1.0),
      makeCheckItem('t1', 'Fiber-Tray', 'fiber_tray', 'schematic', [0, 2.68, 0], 4.0, 0.08, 0.3),
      makeCheckItem('t2', 'Fiber-Spine', 'fiber_tray', 'schematic', [1.5, 2.68, 0], 0.3, 0.08, 3.0),
      makeCheckItem('w1', 'North Wall', 'wall', 'plan_item', [0, 1.5, -4.8], 10.0, 3.0, 0.2),
      makeCheckItem('r-wall', 'Wall-Cab', 'rack', 'cmdb_asset', [2, 1.5, -4.65], 0.6, 1.0, 0.3, { allowWallContact: true }),
    ], bounds);
    expect(cleanReport.valid).toBe(true);
    expect(cleanReport.errorCount).toBe(0);
    const faultyReport = validateRoomSpatialIntegrity([
      makeCheckItem('r1', 'R-01', 'rack', 'cmdb_asset', [0, 1.0, 0], 0.8, 2.0, 1.0),
      makeCheckItem('r2', 'R-02', 'rack', 'cmdb_asset', [0.3, 1.0, 0], 0.8, 2.0, 1.0),
      makeCheckItem('col-1', 'Col-A', 'column', 'plan_item', [-2.0, 2.0, 0], 0.6, 4.0, 0.6),
      makeCheckItem('r-col', 'R-Col', 'rack', 'cmdb_asset', [-2.1, 1.0, 0], 0.8, 2.0, 1.0),
      makeCheckItem('low-tray', 'Low-Tray', 'power_tray', 'schematic', [0, 1.5, 0], 3.0, 0.1, 0.3),
      makeCheckItem('r-oob', 'R-OOB', 'rack', 'cmdb_asset', [5.9, 1.0, 0], 0.8, 2.0, 1.0),
    ], bounds);
    expect(faultyReport.valid).toBe(false);
    for (const kind of ['footprint_overlap', 'column_collision', 'tray_collision', 'out_of_bounds']) {
      expect(faultyReport.issues.some((i) => i.kind === kind)).toBe(true);
    }
  });

  it('tags explicit entitySource on all generated room entities and passes spatial integrity validation', () => {
    const placements = buildRackFleetLayout(Array.from({ length: 10 }, (_, i) => makeRack(i)));
    const room = buildDataCenterRoomModel(placements);
    expect(placements.every((p) => p.entitySource === 'cmdb_asset')).toBe(true);
    expect(room.cracUnits.every((u) => u.entitySource === 'schematic')).toBe(true);
    expect(room.trays.every((t) => t.entitySource === 'schematic')).toBe(true);
    const report = validateRoomSpatialIntegrity(extractRoomSpatialCheckItems(room, placements), room.bounds);
    expect(report.valid).toBe(true);
    expect(report.errorCount).toBe(0);
  });

  it.each([10, 100, 300, 1000])('benchmarks full layout + room model + spatial validation for %i racks', (size) => {
    const racks = Array.from({ length: size }, (_, i) => makeRack(i, { site_label: 'DC-A', row: String.fromCharCode(65 + (Math.floor(i / 10) % 26)) }));
    const t0 = performance.now();
    const placements = buildRackFleetLayout(racks);
    const room = buildDataCenterRoomModel(placements);
    const report = validateRoomSpatialIntegrity(extractRoomSpatialCheckItems(room, placements), room.bounds);
    const elapsedMs = performance.now() - t0;
    console.info(`[fleetLayout benchmark] ${size} racks: ${elapsedMs.toFixed(2)}ms (checked=${report.checkedItemCount}, valid=${report.valid})`);
    expect(placements).toHaveLength(size);
    expect(report.valid).toBe(true);
    expect(elapsedMs).toBeLessThan(1500);
  });

  it('supports switching auto-layout between face-to-face cold_aisle and unidirectional same_direction', () => {
    const racks = Array.from({ length: 40 }, (_, i) => makeRack(i, { site_label: 'DC-A', row: String.fromCharCode(65 + Math.floor(i / 10)) }));
    const coldPlacements = buildRackFleetLayout(racks, { facingMode: 'cold_aisle' });
    const coldRoom = buildDataCenterRoomModel(coldPlacements, [], { facingMode: 'cold_aisle' });
    expect(coldPlacements.some(p => p.facing === 1)).toBe(true);
    expect(coldPlacements.some(p => p.facing === -1)).toBe(true);
    expect(coldRoom.coldAisles.length).toBeGreaterThan(0);
    const sameDirPlacements = buildRackFleetLayout(racks, { facingMode: 'same_direction' });
    expect(sameDirPlacements.every(p => p.facing === 1 && p.rotationY === 0)).toBe(true);
    expect(buildDataCenterRoomModel(sameDirPlacements, [], { facingMode: 'same_direction' }).coldAisles).toHaveLength(0);
  });
});
