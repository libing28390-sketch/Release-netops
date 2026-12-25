import { describe, expect, it } from 'vitest';
import {
  SpatialLayoutItem, SpatialPlanLayout, buildSpatial3DOverrides, detectSpatialCollisions2D,
  findCollisionFreePosition, getRotatedItemAabb2D, isSpatialPlanCalibrated, metersToPixel,
  pixelToMeters, snapMetersToGrid, spatialItemTo2D, spatialItemTo3D,
} from './spatialCoordinates';

const makeItem = (overrides: Partial<SpatialLayoutItem> = {}): SpatialLayoutItem => ({
  id: 'item-1', item_type: 'rack', label: 'Rack-A01', rack_id: 'rack-1', x_m: 2.0, y_m: 3.0, z_m: 0,
  width_m: 0.6, depth_m: 1.2, height_m: 2.0, rotation_deg: 0, mount_surface: 'floor', ...overrides,
});

describe('spatialCoordinates', () => {
  describe('spatialItemTo3D', () => {
    it('maps floor-mounted 2D coordinates and rotation into Three.js 3D space', () => {
      const pose = spatialItemTo3D(makeItem({ x_m: 4.5, y_m: 2.25, z_m: 0, rotation_deg: 90 }));
      expect(pose.x).toBe(4.5);
      expect(pose.y).toBe(1.0);
      expect(pose.z).toBe(2.25);
      expect(pose.rotation_y_rad).toBeCloseTo(-Math.PI / 2, 10);
      expect(pose.position).toEqual([4.5, 1.0, 2.25]);
    });
    it('maps elevated wall/pillar rack z_m to 3D y center height', () => {
      const pose = spatialItemTo3D(makeItem({ id: 'wall-rack', x_m: 1.2, y_m: 0.3, z_m: 2.1, height_m: 0.6, rotation_deg: -45, mount_surface: 'wall' }));
      expect(pose.x).toBe(1.2);
      expect(pose.y).toBeCloseTo(2.4, 10);
      expect(pose.z).toBe(0.3);
      expect(pose.rotation_y_rad).toBeCloseTo(Math.PI / 4, 10);
    });
    it('rejects non-finite or non-positive dimensions', () => {
      expect(() => spatialItemTo3D(makeItem({ width_m: 0 }))).toThrow(RangeError);
      expect(() => spatialItemTo3D(makeItem({ height_m: -1 }))).toThrow(RangeError);
      expect(() => spatialItemTo3D(makeItem({ x_m: Number.NaN }))).toThrow(RangeError);
    });
  });

  describe('pixel / meter conversions and grid snapping', () => {
    it('converts meters <-> pixels accurately with and without non-zero origin', () => {
      expect(metersToPixel(5.5, 40)).toBe(220);
      expect(pixelToMeters(220, 40)).toBe(5.5);
      expect(metersToPixel(5.5, 50, 1.5)).toBe(200);
      expect(pixelToMeters(200, 50, 1.5)).toBe(5.5);
    });
    it('transforms item footprint into 2D canvas pixel coordinates', () => {
      const pose2d = spatialItemTo2D(makeItem({ x_m: 3.0, y_m: 4.0, z_m: 1.8, width_m: 0.8, depth_m: 1.0, height_m: 0.6, rotation_deg: 30 }), 100, 1.0, 2.0);
      expect(pose2d).toMatchObject({ cx_px: 200, cy_px: 200, width_px: 80, depth_px: 100, left_px: 160, top_px: 150, rotation_deg: 30, z_m: 1.8 });
    });
    it('snaps metric coordinates to grid cleanly without floating-point drift', () => {
      expect(snapMetersToGrid(1.24, 0.25)).toBe(1.25);
      expect(snapMetersToGrid(0.31, 0.1)).toBe(0.3);
      expect(snapMetersToGrid(-0.14, 0.1)).toBe(-0.1);
      expect(snapMetersToGrid(1.23, 0)).toBe(1.23);
    });
    it('rejects invalid scale in pixel/meter conversion', () => {
      expect(() => metersToPixel(1, 0)).toThrow(RangeError);
      expect(() => pixelToMeters(100, -20)).toThrow(RangeError);
    });
  });

  describe('detectSpatialCollisions2D', () => {
    it('detects overlapping floor items and ignores flush side-by-side placement', () => {
      const a = makeItem({ id: 'a', x_m: 1.0, y_m: 1.0 });
      expect(detectSpatialCollisions2D([a, makeItem({ id: 'b', x_m: 1.6, y_m: 1.0 })])).toEqual([]);
      const collisions = detectSpatialCollisions2D([a, makeItem({ id: 'c', x_m: 1.4, y_m: 1.2 })]);
      expect(collisions).toHaveLength(1);
      expect(collisions[0]).toMatchObject({ item_a_id: 'a', item_b_id: 'c', overlap_xy: true, overlap_z: true });
    });
    it('allows legal vertical stacking when Z intervals are disjoint or flush', () => {
      const floorRack = makeItem({ id: 'floor-rack', label: 'Floor-Rack', y_m: 2.0, depth_m: 1.0 });
      expect(detectSpatialCollisions2D([floorRack, makeItem({ id: 'wall-rack-above', label: 'Wall-Rack-Above', y_m: 2.0, z_m: 2.1, depth_m: 0.5, height_m: 0.6, mount_surface: 'wall' })])).toEqual([]);
      expect(detectSpatialCollisions2D([floorRack, makeItem({ id: 'flush-stack', label: 'Flush-Stack', y_m: 2.0, z_m: 2.0, depth_m: 0.8, height_m: 0.4, mount_surface: 'rack_mounted' })])).toEqual([]);
      const collisions = detectSpatialCollisions2D([floorRack, makeItem({ id: 'wall-rack-overlap', label: 'Wall-Rack-Overlap', y_m: 2.0, z_m: 1.7, depth_m: 0.5, height_m: 0.6, mount_surface: 'wall' })]);
      expect(collisions).toHaveLength(1);
      expect(collisions[0].z_a_range).toEqual([0, 2.0]);
      expect(collisions[0].z_b_range).toEqual([1.7, 2.3]);
    });
    it('accounts for rotation when checking 2D footprint collisions', () => {
      const longRack = makeItem({ id: 'long', x_m: 0, y_m: 0, width_m: 2.0, depth_m: 0.6 });
      const sideNeighbor = makeItem({ id: 'side', x_m: 0.7, y_m: 0, width_m: 0.6, depth_m: 0.6 });
      const verticalNeighbor = makeItem({ id: 'vert', x_m: 0, y_m: 0.9, width_m: 0.6, depth_m: 0.6 });
      expect(detectSpatialCollisions2D([longRack, sideNeighbor])).toHaveLength(1);
      expect(detectSpatialCollisions2D([longRack, verticalNeighbor])).toHaveLength(0);
      const rotatedLong = { ...longRack, rotation_deg: 90 };
      expect(detectSpatialCollisions2D([rotatedLong, sideNeighbor])).toHaveLength(0);
      expect(detectSpatialCollisions2D([rotatedLong, verticalNeighbor])).toHaveLength(1);
      const diagA = makeItem({ id: 'da', x_m: 0, y_m: 0, width_m: 2.0, depth_m: 0.6, rotation_deg: 45 });
      expect(detectSpatialCollisions2D([diagA, makeItem({ id: 'dh', x_m: 0.75, y_m: 0.75, width_m: 0.5, depth_m: 0.5 })])).toHaveLength(1);
      expect(detectSpatialCollisions2D([diagA, makeItem({ id: 'dm', x_m: 0.75, y_m: -0.75, width_m: 0.5, depth_m: 0.5 })])).toHaveLength(0);
      const aabb = getRotatedItemAabb2D(rotatedLong);
      expect(aabb.maxX - aabb.minX).toBeCloseTo(0.6, 10);
      expect(aabb.maxY - aabb.minY).toBeCloseTo(2.0, 10);
    });
    it('ignores non-collidable structural/annotation types such as door, wall, and hotspot', () => {
      expect(detectSpatialCollisions2D((['rack', 'door', 'wall', 'hotspot'] as const).map((item_type, i) => makeItem({ id: `${item_type}-${i}`, x_m: 1, y_m: 1, item_type })))).toEqual([]);
    });
  });

  describe('isSpatialPlanCalibrated', () => {
    it('detects calibrated vs uncalibrated plans', () => {
      const cases: Array<[{ calibrated?: boolean; meters_per_px: number | null }, boolean]> = [
        [{ calibrated: false, meters_per_px: 0.02 }, false],
        [{ calibrated: undefined, meters_per_px: null }, false],
        [{ calibrated: undefined, meters_per_px: 0 }, false],
        [{ calibrated: true, meters_per_px: 0.02 }, true],
        [{ calibrated: undefined, meters_per_px: 0.02 }, true],
      ];
      for (const [plan, expected] of cases) expect(isSpatialPlanCalibrated(plan)).toBe(expected);
    });
  });

  describe('buildSpatial3DOverrides', () => {
    it('derives centered 3D rack poses and equipment items from saved 2D layout', () => {
      const layout: SpatialPlanLayout = {
        plan: {
          id: 'plan-1', site_id: 'site-1', location_id: 'loc-1', plan_kind: 'room', name: 'Hall 1',
          width_m: 20, depth_m: 10, origin_x_m: 0, origin_y_m: 0, axis_convention: 'right_forward_up',
          meters_per_px: 0.02, rotation_deg: 0, background_storage_key: '', background_width_px: null,
          background_height_px: null, calibration_revision: 1, revision: 1,
        },
        calibrated: true, collisions: [],
        items: [
          makeItem({ id: 'i-floor', rack_id: 'rack-floor', x_m: 12, y_m: 7, rotation_deg: 180 }),
          makeItem({ id: 'i-pillar', rack_id: 'rack-pillar', x_m: 8, y_m: 5, z_m: 1.5, height_m: 0.5, mount_surface: 'pillar' }),
          makeItem({ id: 'i-unbound', label: 'Unbound-R1', rack_id: null, x_m: 14, y_m: 6 }),
          makeItem({ id: 'i-crac', item_type: 'crac', label: 'CRAC-1', rack_id: null, x_m: 15, y_m: 5, width_m: 1.2, depth_m: 0.9, height_m: 2.1 }),
        ],
      };
      const overrides = buildSpatial3DOverrides(layout);
      expect(overrides.planWidthM).toBe(20);
      expect(overrides.planDepthM).toBe(10);
      expect(overrides.planName).toBe('Hall 1');
      expect(overrides.rackPosById['rack-floor']).toMatchObject({ position: [2, 0, 2], facing: -1, mountSurface: 'floor', zBottomM: 0 });
      expect(overrides.rackPosById['rack-pillar']).toMatchObject({ position: [-2, 1.5, 0], facing: 1, mountSurface: 'pillar', zBottomM: 1.5 });
      expect(overrides.unboundRackItems).toHaveLength(1);
      expect(overrides.unboundRackItems[0]).toMatchObject({ id: 'i-unbound', label: 'Unbound-R1', position: [4, 0, 1] });
      expect(overrides.equipmentItems).toHaveLength(1);
      expect(overrides.equipmentItems[0]).toMatchObject({ id: 'i-crac', kind: 'crac', label: 'CRAC-1', position: [5, 0, 0] });
    });
  });

  describe('findCollisionFreePosition', () => {
    it('places 25 consecutive racks in orderly rows with zero collisions', () => {
      const plan = { width_m: 12, depth_m: 8, origin_x_m: 0, origin_y_m: 0 };
      const placed: SpatialLayoutItem[] = [];
      for (let i = 0; i < 25; i += 1) {
        const res = findCollisionFreePosition(plan, placed, { item_type: 'rack', width_m: 0.6, depth_m: 1.2, height_m: 2.0, z_m: 0 }, 0.25);
        expect(res.foundFreeSlot).toBe(true);
        placed.push(makeItem({ id: `rack-${i + 1}`, label: `机柜-${i + 1}`, x_m: res.x_m, y_m: res.y_m }));
      }
      expect(detectSpatialCollisions2D(placed)).toEqual([]);
    });
    it('reports foundFreeSlot=false when a tiny room is physically full', () => {
      const res = findCollisionFreePosition({ width_m: 1.2, depth_m: 1.4, origin_x_m: 0, origin_y_m: 0 }, [makeItem({ id: 'r1', x_m: 0.6, y_m: 0.7, width_m: 0.8 })], { item_type: 'rack', width_m: 0.8, depth_m: 1.2, height_m: 2.0, z_m: 0 }, 0.25);
      expect(res.foundFreeSlot).toBe(false);
    });
  });
});
