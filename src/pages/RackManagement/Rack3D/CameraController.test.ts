import { describe, expect, it } from 'vitest';
import {
  calculateDeviceFocusPose,
  calculateRackFitDistance,
  calculateRoomCameraPose,
  layoutScreenSpaceLabels,
  resolveCutawayWallState,
  resolveRackLodTier,
  RoomCameraBounds,
} from './CameraController';
import {
  deriveHonestRackHealth,
  resolveCustomFacilityVisible,
  resolveEffectiveBusinessView,
  resolveHonestThermalVisual,
  resolveRackCabinetRenderTransform,
  resolveRackLabelTopOffset,
  resolveRoomLayers,
  type RoomSceneRackPlacement,
} from './DataCenterRoomScene';
import type { RackSummary } from '../types';

const U_HEIGHT_3D = 0.4445;

describe('rack camera framing', () => {
  it.each([24, 42, 48])('keeps a %iU rack inside desktop and narrow viewports', totalU => {
    const framedHeight = totalU * U_HEIGHT_3D + 1.2;

    for (const aspect of [16 / 9, 4 / 3, 9 / 16]) {
      const distance = calculateRackFitDistance(framedHeight, 6.3, 45, aspect);
      const visibleHeight = 2 * distance * Math.tan((45 * Math.PI / 180) / 2);
      const visibleWidth = visibleHeight * aspect;

      expect(visibleHeight).toBeGreaterThanOrEqual(framedHeight);
      expect(visibleWidth).toBeGreaterThanOrEqual(6.3);
    }
  });

  it('supports macro spot focus with exact X/Y targeting, front/rear face, and close standoff', () => {
    const leftFront = calculateDeviceFocusPose(
      {
        centerX: -1.72,
        centerY: 4.0,
        centerZ: 0,
        width: 4.78,
        height: 0.44,
        depth: 7.5,
        face: 'front',
        distance: 1.18,
        spotLabel: '左侧灯/铭牌',
        timestamp: 100,
      },
      6.0,
      10.0,
      42,
      16 / 9,
    );
    expect(leftFront.lookAt[0]).toBeCloseTo(-1.72, 2);
    expect(leftFront.position[0]).toBeCloseTo(-1.72, 2);
    expect(leftFront.distance).toBeCloseTo(1.18, 2);
    expect(leftFront.position[2]).toBeGreaterThan(leftFront.lookAt[2]);

    const rearPsu = calculateDeviceFocusPose(
      {
        centerX: 0,
        centerY: 4.0,
        centerZ: 0,
        width: 4.78,
        height: 0.44,
        depth: 7.5,
        face: 'rear',
        distance: 2.15,
        timestamp: 200,
      },
      6.0,
      10.0,
      42,
      16 / 9,
    );
    expect(rearPsu.position[2]).toBeLessThan(rearPsu.lookAt[2]);
    expect(rearPsu.distance).toBeCloseTo(2.15, 2);
  });
});

describe('schematic rack footprint transform', () => {
  it('keeps a rotated non-square 2D placeholder aligned to its measured footprint', () => {
    const rotationY = Math.PI / 2;
    const placement: RoomSceneRackPlacement = {
      rack: makeRack({ id: '__preview__:rotated-rack' }),
      instanceIndex: 0,
      groupKey: 'custom-2d',
      groupLabel: '2D Plan',
      zoneKind: 'general',
      archetype: 'standard',
      facing: 1,
      rotationY,
      inferred: true,
      entitySource: 'plan_item',
      position: [0, 1.05, 0],
      schematicFootprint: { width: 0.6, height: 2.1, depth: 1.2 },
    };
    const transform = resolveRackCabinetRenderTransform(placement);

    expect(transform.rotationY).toBeCloseTo(rotationY);
    expect(transform.footprint).toEqual({ width: 0.6, height: 2.1, depth: 1.2 });
    expect(transform.scale[0]).toBeCloseTo(0.6 / 0.82);
    expect(transform.scale[1]).toBeCloseTo(2.1 / 2);
    expect(transform.scale[2]).toBeCloseTo(1.2 / 0.96);
    expect(resolveRackLabelTopOffset(placement)).toBeCloseTo(1.17);
  });
});

const SAMPLE_ROOM_BOUNDS: RoomCameraBounds = {
  minX: -6,
  maxX: 6,
  minZ: -5,
  maxZ: 5,
  width: 12,
  depth: 10,
  centerX: 0,
  centerZ: 0,
  ceilingY: 4.25,
};

function makeRack(overrides: Partial<RackSummary> = {}): RackSummary {
  return {
    id: 'rack-1',
    name: 'R-01',
    datacenter: 'DC1',
    room: 'RoomA',
    row: 'A',
    total_u: 42,
    description: '',
    status: 'active',
    created_at: '',
    updated_at: '',
    site_label: 'DC1',
    device_count: 0,
    front_used: 0,
    rear_used: 0,
    used_u: 0,
    available_u: 42,
    u_utilization_pct: 0,
    power_used_watts: 0,
    power_utilization_pct: 0,
    monitored_device_count: 0,
    healthy_device_count: 0,
    offline_device_count: 0,
    unknown_monitoring_device_count: 0,
    unlinked_asset_count: 0,
    unmonitored_device_count: 0,
    invalid_device_count: 0,
    health_status: 'empty',
    data_quality_status: 'empty',
    ...overrides,
  };
}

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
    const narrow = calculateRoomCameraPose(SAMPLE_ROOM_BOUNDS, 'cutaway', 1.05);
    expect(narrow.distance).toBeGreaterThan(wide.distance);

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
    const defaultCutaway = resolveCutawayWallState('cutaway', [12, 10, 12], [0, 1, 0]);
    expect(defaultCutaway.showFrontWall).toBe(false);
    expect(defaultCutaway.showRightWall).toBe(false);
    expect(defaultCutaway.showBackWall).toBe(true);
    expect(defaultCutaway.showLeftWall).toBe(true);
    expect(defaultCutaway.showCeiling).toBe(false);
    expect(defaultCutaway.wallRaycastEnabled).toBe(false);

    // Dynamic quadrant cutaway when camera orbits to opposite (-X, -Z) corner
    const oppositeCutaway = resolveCutawayWallState('cutaway', [-12, 10, -12], [0, 1, 0]);
    expect(oppositeCutaway.showFrontWall).toBe(true);
    expect(oppositeCutaway.showRightWall).toBe(true);
    expect(oppositeCutaway.showBackWall).toBe(false);
    expect(oppositeCutaway.showLeftWall).toBe(false);
    expect(oppositeCutaway.showCeiling).toBe(false);

    // Top view hides all four tall walls and roof
    const topCutaway = resolveCutawayWallState('top', [0, 22, 1], [0, 1, 0]);
    expect(topCutaway.showBackWall).toBe(false);
    expect(topCutaway.showLeftWall).toBe(false);
    expect(topCutaway.showFrontWall).toBe(false);
    expect(topCutaway.showRightWall).toBe(false);
    expect(topCutaway.showCeiling).toBe(false);
    expect(topCutaway.wallRaycastEnabled).toBe(false);
  });
});

describe('smart billboard label collision avoidance & LOD (ROOM-011 & ROOM-017)', () => {
  it('always preserves selected/hovered labels and culls crowded lower-priority overlaps', () => {
    const placed = layoutScreenSpaceLabels(
      [
        { id: 'rack:selected', screenX: 400, screenY: 300, width: 100, height: 20, priority: 1000, distance: 12 },
        { id: 'rack:hovered', screenX: 405, screenY: 302, width: 100, height: 20, priority: 950, distance: 11 },
        { id: 'rack:near-1', screenX: 402, screenY: 300, width: 100, height: 20, priority: 200, distance: 8 },
        { id: 'rack:near-2', screenX: 402, screenY: 300, width: 100, height: 20, priority: 200, distance: 9 },
        { id: 'rack:near-3', screenX: 402, screenY: 300, width: 100, height: 20, priority: 200, distance: 10 },
        { id: 'rack:near-4', screenX: 402, screenY: 300, width: 100, height: 20, priority: 200, distance: 11 },
        { id: 'rack:far-clear', screenX: 700, screenY: 300, width: 100, height: 20, priority: 200, distance: 15 },
      ],
      1280,
      720,
      6,
    );

    const ids = new Set(placed.map(p => p.id));
    expect(ids.has('rack:selected')).toBe(true);
    expect(ids.has('rack:hovered')).toBe(true);
    expect(ids.has('rack:far-clear')).toBe(true);
    // At most 2 nudged spots (-24, +24) exist around (400,300), so at least 2 of the 4 stacked low-priority labels must be culled
    const stackedKept = ['rack:near-1', 'rack:near-2', 'rack:near-3', 'rack:near-4'].filter(id => ids.has(id));
    expect(stackedKept.length).toBeLessThanOrEqual(2);
  });

  it('switches LOD tiers cleanly at 30 and 100 rack thresholds', () => {
    expect(resolveRackLodTier(10)).toBe('high');
    expect(resolveRackLodTier(30)).toBe('high');
    expect(resolveRackLodTier(31)).toBe('medium');
    expect(resolveRackLodTier(100)).toBe('medium');
    expect(resolveRackLodTier(101)).toBe('low');
    expect(resolveRackLodTier(300)).toBe('low');
  });
});

describe('honest layers & visual state semantics (ROOM-010 & ROOM-013)', () => {
  it('resolves both new ROOM-010 layer keys and legacy aliases independently', () => {
    const legacy = resolveRoomLayers({
      trays: false,
      odf: true,
      cooling: false,
      containment: false,
      fireMep: false,
      architecture: false,
      airflow: true,
    });
    expect(legacy).toEqual({
      racks: true,
      odf: true,
      trays: false,
      coldAisle: false,
      cooling: false,
      fire: false,
      walls: false,
      airflow: true,
    });

    const modern = resolveRoomLayers({
      racks: false,
      odf: true,
      trays: true,
      coldAisle: true,
      cooling: true,
      fire: false,
      walls: true,
      airflow: false,
    });
    expect(modern.racks).toBe(false);
    expect(modern.fire).toBe(false);
    expect(modern.coldAisle).toBe(true);
  });

  it('never maps unmonitored/empty racks to healthy normal and never fabricates thermal data', () => {
    const emptyRack = makeRack();
    expect(deriveHonestRackHealth(emptyRack)).toBe('unknown');

    const unmonitoredRack = makeRack({
      device_count: 3,
      used_u: 6,
      health_status: 'unknown',
      monitored_device_count: 0,
    });
    expect(deriveHonestRackHealth(unmonitoredRack)).toBe('unknown');

    const healthyMonitored = makeRack({
      device_count: 2,
      used_u: 4,
      health_status: 'healthy',
      monitored_device_count: 2,
      healthy_device_count: 2,
    });
    expect(deriveHonestRackHealth(healthyMonitored)).toBe('normal');

    const noThermal = resolveHonestThermalVisual(emptyRack);
    expect(noThermal.hasData).toBe(false);
    expect(noThermal.exhaustC).toBeNull();
    expect(noThermal.color).toBe('#64748b');

    const forcedNoData = resolveHonestThermalVisual(
      makeRack({ power_used_watts: 3000 }),
      { thermalSource: 'no_data', exhaustTempC: null },
    );
    expect(forcedNoData.hasData).toBe(false);
    expect(forcedNoData.color).toBe('#64748b');

    expect(resolveEffectiveBusinessView(undefined, 'physical')).toBe('standard');
    expect(resolveEffectiveBusinessView('optical', 'physical')).toBe('optical');
  });

  it('gates 2D custom facility items (wall/column/door, fire, fiber_tray) by independent layers', () => {
    const layers = resolveRoomLayers({
      racks: true,
      odf: true,
      trays: false,
      coldAisle: true,
      cooling: true,
      fire: false,
      walls: false,
      airflow: false,
    });
    expect(resolveCustomFacilityVisible('wall', layers)).toBe(false);
    expect(resolveCustomFacilityVisible('column', layers)).toBe(false);
    expect(resolveCustomFacilityVisible('door', layers)).toBe(false);
    expect(resolveCustomFacilityVisible('fire', layers)).toBe(false);
    expect(resolveCustomFacilityVisible('fiber_tray', layers)).toBe(false);
    expect(resolveCustomFacilityVisible('asset', layers)).toBe(true);
    expect(resolveCustomFacilityVisible('console', layers)).toBe(true);
  });
});
