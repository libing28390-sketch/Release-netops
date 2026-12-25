import { describe, expect, it } from 'vitest';
import { calculateDeviceFocusPose, calculateRackFitDistance, calculateRoomCameraPose, layoutScreenSpaceLabels, resolveCutawayWallState, resolveRackLodTier, RoomCameraBounds } from './CameraController';
import { deriveHonestRackHealth, resolveCustomFacilityVisible, resolveEffectiveBusinessView, resolveHonestThermalVisual, resolveRackCabinetRenderTransform, resolveRackLabelTopOffset, resolveRoomLayers, type RoomSceneRackPlacement } from './DataCenterRoomScene';
import { makeRackSummary } from '../../../test/rackFixtures';

const U_HEIGHT_3D = 0.4445;
const SAMPLE_ROOM_BOUNDS: RoomCameraBounds = { minX: -6, maxX: 6, minZ: -5, maxZ: 5, width: 12, depth: 10, centerX: 0, centerZ: 0, ceilingY: 4.25 };
const makeRack = (overrides = {}) => makeRackSummary({ name: 'R-01', datacenter: 'DC1', room: 'RoomA', row: 'A', site_label: 'DC1', power_utilization_pct: 0, ...overrides });

describe('rack camera framing', () => {
  it.each([24, 42, 48])('keeps a %iU rack inside desktop and narrow viewports', totalU => {
    const framedHeight = totalU * U_HEIGHT_3D + 1.2;
    for (const aspect of [16 / 9, 4 / 3, 9 / 16]) {
      const distance = calculateRackFitDistance(framedHeight, 6.3, 45, aspect);
      const visibleHeight = 2 * distance * Math.tan((45 * Math.PI / 180) / 2);
      expect(visibleHeight).toBeGreaterThanOrEqual(framedHeight);
      expect(visibleHeight * aspect).toBeGreaterThanOrEqual(6.3);
    }
  });

  it('supports macro spot focus with exact X/Y targeting, front/rear face, and close standoff', () => {
    const leftFront = calculateDeviceFocusPose({ centerX: -1.72, centerY: 4.0, centerZ: 0, width: 4.78, height: 0.44, depth: 7.5, face: 'front', distance: 1.18, spotLabel: '左侧灯/铭牌', timestamp: 100 }, 6.0, 10.0, 42, 16 / 9);
    expect(leftFront.lookAt[0]).toBeCloseTo(-1.72, 2);
    expect(leftFront.position[0]).toBeCloseTo(-1.72, 2);
    expect(leftFront.distance).toBeCloseTo(1.18, 2);
    expect(leftFront.position[2]).toBeGreaterThan(leftFront.lookAt[2]);
    const rearPsu = calculateDeviceFocusPose({ centerX: 0, centerY: 4.0, centerZ: 0, width: 4.78, height: 0.44, depth: 7.5, face: 'rear', distance: 2.15, timestamp: 200 }, 6.0, 10.0, 42, 16 / 9);
    expect(rearPsu.position[2]).toBeLessThan(rearPsu.lookAt[2]);
    expect(rearPsu.distance).toBeCloseTo(2.15, 2);
  });
});

describe('schematic rack footprint transform', () => {
  it('keeps a rotated non-square 2D placeholder aligned to its measured footprint', () => {
    const placement: RoomSceneRackPlacement = {
      rack: makeRack({ id: '__preview__:rotated-rack' }), instanceIndex: 0, groupKey: 'custom-2d',
      groupLabel: '2D Plan', zoneKind: 'general', archetype: 'standard', facing: 1,
      rotationY: Math.PI / 2, inferred: true, entitySource: 'plan_item', position: [0, 1.05, 0],
      schematicFootprint: { width: 0.6, height: 2.1, depth: 1.2 },
    };
    const transform = resolveRackCabinetRenderTransform(placement);
    expect(transform.rotationY).toBeCloseTo(Math.PI / 2);
    expect(transform.footprint).toEqual({ width: 0.6, height: 2.1, depth: 1.2 });
    expect(transform.scale[0]).toBeCloseTo(0.6 / 0.82);
    expect(transform.scale[1]).toBeCloseTo(2.1 / 2);
    expect(transform.scale[2]).toBeCloseTo(1.2 / 0.96);
    expect(resolveRackLabelTopOffset(placement)).toBeCloseTo(1.17);
  });
});

describe('3D room oblique cutaway camera & bounds framing (ROOM-005)', () => {
  it('defaults cutaway/overview/reset to oblique ~45° azimuth and 38°-45° elevation', () => {
    for (const preset of ['cutaway', 'overview', 'reset'] as const) {
      const pose = calculateRoomCameraPose(SAMPLE_ROOM_BOUNDS, preset, 16 / 9);
      expect(pose.azimuthDeg).toBeCloseTo(45, 1);
      expect(pose.elevationDeg).toBeGreaterThanOrEqual(38);
      expect(pose.elevationDeg).toBeLessThanOrEqual(45);
      expect(pose.position[0]).toBeGreaterThan(SAMPLE_ROOM_BOUNDS.centerX);
      expect(pose.position[1]).toBeGreaterThan(3);
      expect(pose.position[2]).toBeGreaterThan(SAMPLE_ROOM_BOUNDS.centerZ);
    }
  });
  it('expands fit distance cleanly for narrower viewports (e.g. right panel open) and low-FOV mode', () => {
    const wide = calculateRoomCameraPose(SAMPLE_ROOM_BOUNDS, 'cutaway', 16 / 9);
    expect(calculateRoomCameraPose(SAMPLE_ROOM_BOUNDS, 'cutaway', 1.05).distance).toBeGreaterThan(wide.distance);
    const lowFov = calculateRoomCameraPose(SAMPLE_ROOM_BOUNDS, 'cutaway', 16 / 9, { lowFovMode: true });
    expect(lowFov.fov).toBeLessThan(wide.fov);
    expect(lowFov.distance).toBeGreaterThan(wide.distance);
  });
  it('frames top-down view cleanly above room without gimbal lock', () => {
    const topPose = calculateRoomCameraPose(SAMPLE_ROOM_BOUNDS, 'top', 16 / 9);
    expect(topPose.elevationDeg).toBeGreaterThanOrEqual(80);
    expect(topPose.position[1]).toBeGreaterThan(10);
    expect(topPose.position[2]).toBeGreaterThan(SAMPLE_ROOM_BOUNDS.centerZ);
  });
  it('hides near-side walls and roof in cutaway & top modes and disables wall raycasting', () => {
    expect(resolveCutawayWallState('cutaway', [12, 10, 12], [0, 1, 0])).toMatchObject({ showFrontWall: false, showRightWall: false, showBackWall: true, showLeftWall: true, showCeiling: false, wallRaycastEnabled: false });
    expect(resolveCutawayWallState('cutaway', [-12, 10, -12], [0, 1, 0])).toMatchObject({ showFrontWall: true, showRightWall: true, showBackWall: false, showLeftWall: false, showCeiling: false });
    expect(resolveCutawayWallState('top', [0, 22, 1], [0, 1, 0])).toMatchObject({ showBackWall: false, showLeftWall: false, showFrontWall: false, showRightWall: false, showCeiling: false, wallRaycastEnabled: false });
  });
});

describe('smart billboard label collision avoidance & LOD (ROOM-011 & ROOM-017)', () => {
  it('always preserves selected/hovered labels and culls crowded lower-priority overlaps', () => {
    const ids = new Set(layoutScreenSpaceLabels([
      { id: 'rack:selected', screenX: 400, screenY: 300, width: 100, height: 20, priority: 1000, distance: 12 },
      { id: 'rack:hovered', screenX: 405, screenY: 302, width: 100, height: 20, priority: 950, distance: 11 },
      ...[1, 2, 3, 4].map(i => ({ id: `rack:near-${i}`, screenX: 402, screenY: 300, width: 100, height: 20, priority: 200, distance: 7 + i })),
      { id: 'rack:far-clear', screenX: 700, screenY: 300, width: 100, height: 20, priority: 200, distance: 15 },
    ], 1280, 720, 6).map(p => p.id));
    expect(ids.has('rack:selected')).toBe(true);
    expect(ids.has('rack:hovered')).toBe(true);
    expect(ids.has('rack:far-clear')).toBe(true);
    expect(['rack:near-1', 'rack:near-2', 'rack:near-3', 'rack:near-4'].filter(id => ids.has(id)).length).toBeLessThanOrEqual(2);
  });
  it('switches LOD tiers cleanly at 30 and 100 rack thresholds', () => {
    for (const [count, tier] of [[10, 'high'], [30, 'high'], [31, 'medium'], [100, 'medium'], [101, 'low'], [300, 'low']] as const) {
      expect(resolveRackLodTier(count)).toBe(tier);
    }
  });
});

describe('honest layers & visual state semantics (ROOM-010 & ROOM-013)', () => {
  it('resolves both new ROOM-010 layer keys and legacy aliases independently', () => {
    expect(resolveRoomLayers({ trays: false, odf: true, cooling: false, containment: false, fireMep: false, architecture: false, airflow: true })).toEqual({ racks: true, odf: true, trays: false, coldAisle: false, cooling: false, fire: false, walls: false, airflow: true });
    const modern = resolveRoomLayers({ racks: false, odf: true, trays: true, coldAisle: true, cooling: true, fire: false, walls: true, airflow: false });
    expect(modern.racks).toBe(false);
    expect(modern.fire).toBe(false);
    expect(modern.coldAisle).toBe(true);
  });
  it('never maps unmonitored/empty racks to healthy normal and never fabricates thermal data', () => {
    const emptyRack = makeRack();
    expect(deriveHonestRackHealth(emptyRack)).toBe('unknown');
    expect(deriveHonestRackHealth(makeRack({ device_count: 3, used_u: 6, health_status: 'unknown', monitored_device_count: 0 }))).toBe('unknown');
    expect(deriveHonestRackHealth(makeRack({ device_count: 2, used_u: 4, health_status: 'healthy', monitored_device_count: 2, healthy_device_count: 2 }))).toBe('normal');
    const noThermal = resolveHonestThermalVisual(emptyRack);
    expect(noThermal.hasData).toBe(false);
    expect(noThermal.exhaustC).toBeNull();
    expect(noThermal.color).toBe('#64748b');
    const forcedNoData = resolveHonestThermalVisual(makeRack({ power_used_watts: 3000 }), { thermalSource: 'no_data', exhaustTempC: null });
    expect(forcedNoData.hasData).toBe(false);
    expect(forcedNoData.color).toBe('#64748b');
    expect(resolveEffectiveBusinessView(undefined, 'physical')).toBe('standard');
    expect(resolveEffectiveBusinessView('optical', 'physical')).toBe('optical');
  });
  it('gates 2D custom facility items (wall/column/door, fire, fiber_tray) by independent layers', () => {
    const layers = resolveRoomLayers({ racks: true, odf: true, trays: false, coldAisle: true, cooling: true, fire: false, walls: false, airflow: false });
    for (const hidden of ['wall', 'column', 'door', 'fire', 'fiber_tray'] as const) expect(resolveCustomFacilityVisible(hidden, layers)).toBe(false);
    for (const visible of ['asset', 'console'] as const) expect(resolveCustomFacilityVisible(visible, layers)).toBe(true);
  });
});
