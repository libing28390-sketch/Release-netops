export type PlanKind = 'room' | 'floor' | 'campus';

export type LayoutItemType =
  | 'rack'
  | 'odf'
  | 'crac'
  | 'pdu'
  | 'ups'
  | 'column'
  | 'door'
  | 'wall'
  | 'hotspot'
  | 'asset';

export type MountSurface = 'floor' | 'wall' | 'pillar' | 'ceiling' | 'rack_mounted';

export interface World3DPose {
  x: number;
  y: number;
  z: number;
  rotation_y_rad: number;
  width_m: number;
  height_m: number;
  depth_m: number;
  position: [number, number, number];
}

export interface SpatialItem2DPose {
  cx_px: number;
  cy_px: number;
  width_px: number;
  depth_px: number;
  left_px: number;
  top_px: number;
  rotation_deg: number;
  z_m: number;
  height_m: number;
}

export interface SpatialPlan {
  id: string;
  tenant_id?: string;
  site_id: string;
  location_id: string;
  plan_kind: PlanKind;
  name: string;
  width_m: number;
  depth_m: number;
  origin_x_m: number;
  origin_y_m: number;
  axis_convention: string;
  meters_per_px: number | null;
  rotation_deg: number;
  background_storage_key: string;
  background_width_px: number | null;
  background_height_px: number | null;
  calibration_revision: number;
  revision: number;
  calibrated?: boolean;
  created_at?: string;
  updated_at?: string;
}

export interface SpatialLayoutItem {
  id: string;
  plan_id?: string;
  item_type: LayoutItemType;
  label: string;
  rack_id?: string | null;
  asset_id?: string | null;
  odf_frame_id?: string | null;
  anchor_location_id?: string | null;
  x_m: number;
  y_m: number;
  z_m: number;
  width_m: number;
  depth_m: number;
  height_m: number;
  rotation_deg: number;
  mount_surface: MountSurface;
  is_authoritative?: boolean | number;
  metadata_json?: string | Record<string, unknown> | null;
  revision?: number;
  world_3d?: World3DPose;
  created_at?: string;
  updated_at?: string;
}

export interface SpatialCollision {
  item_a_id: string;
  item_b_id: string;
  item_a_label?: string;
  item_b_label?: string;
  reason: string;
  overlap_xy: boolean;
  overlap_z: boolean;
  z_a_range: [number, number];
  z_b_range: [number, number];
}

export interface SpatialPlanLayout {
  plan: SpatialPlan;
  items: SpatialLayoutItem[];
  calibrated: boolean;
  collisions: SpatialCollision[];
}

export interface RotatedAabb2D {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
}

export const COLLIDABLE_ITEM_TYPES: ReadonlySet<LayoutItemType> = new Set([
  'rack',
  'odf',
  'crac',
  'pdu',
  'ups',
  'column',
  'asset',
]);

const normalizeZero = (value: number): number => (value === 0 ? 0 : value);

function assertFinite(value: number, fieldName: string): number {
  if (typeof value !== 'number' || !Number.isFinite(value)) {
    throw new RangeError(`${fieldName} must be a finite number`);
  }
  return value;
}

function assertPositive(value: number, fieldName: string): number {
  assertFinite(value, fieldName);
  if (value <= 0) {
    throw new RangeError(`${fieldName} must be greater than 0`);
  }
  return value;
}

export function degreesToRadians(deg: number): number {
  assertFinite(deg, 'deg');
  return normalizeZero((deg * Math.PI) / 180);
}

export function isSpatialPlanCalibrated(
  plan: Pick<SpatialPlan, 'calibrated' | 'meters_per_px'> | null | undefined,
): boolean {
  if (!plan) return false;
  if (plan.calibrated === false) return false;
  return (
    plan.meters_per_px !== null &&
    plan.meters_per_px !== undefined &&
    Number.isFinite(plan.meters_per_px) &&
    plan.meters_per_px > 0
  );
}

/**
 * Convert a 2D metric layout item (bottom-anchored z_m) into canonical Three.js 3D pose.
 * Mapping: x_m -> 3D x, z_m + height_m/2 -> 3D y, y_m -> 3D z, -radians(rotation_deg) -> rotation_y_rad.
 */
export function spatialItemTo3D(
  item: Pick<
    SpatialLayoutItem,
    'x_m' | 'y_m' | 'z_m' | 'width_m' | 'depth_m' | 'height_m' | 'rotation_deg'
  >,
): World3DPose {
  const x = normalizeZero(assertFinite(item.x_m, 'x_m'));
  const z = normalizeZero(assertFinite(item.y_m, 'y_m'));
  const zBottom = assertFinite(item.z_m, 'z_m');
  const width_m = assertPositive(item.width_m, 'width_m');
  const depth_m = assertPositive(item.depth_m, 'depth_m');
  const height_m = assertPositive(item.height_m, 'height_m');
  const y = normalizeZero(zBottom + height_m / 2);
  const rotation_y_rad = normalizeZero(-degreesToRadians(assertFinite(item.rotation_deg, 'rotation_deg')));

  return {
    x,
    y,
    z,
    rotation_y_rad,
    width_m,
    height_m,
    depth_m,
    position: [x, y, z],
  };
}

export function metersToPixel(meters: number, pxPerMeter: number, originM = 0): number {
  assertFinite(meters, 'meters');
  assertPositive(pxPerMeter, 'pxPerMeter');
  assertFinite(originM, 'originM');
  return normalizeZero((meters - originM) * pxPerMeter);
}

export function pixelToMeters(pixels: number, pxPerMeter: number, originM = 0): number {
  assertFinite(pixels, 'pixels');
  assertPositive(pxPerMeter, 'pxPerMeter');
  assertFinite(originM, 'originM');
  return normalizeZero(originM + pixels / pxPerMeter);
}

export function snapMetersToGrid(value: number, gridM: number): number {
  assertFinite(value, 'value');
  if (!Number.isFinite(gridM) || gridM <= 0) {
    return normalizeZero(value);
  }
  return normalizeZero(Number((Math.round(value / gridM) * gridM).toFixed(6)));
}

export function spatialItemTo2D(
  item: Pick<
    SpatialLayoutItem,
    'x_m' | 'y_m' | 'z_m' | 'width_m' | 'depth_m' | 'height_m' | 'rotation_deg'
  >,
  pxPerMeter: number,
  originX_m = 0,
  originY_m = 0,
): SpatialItem2DPose {
  assertPositive(pxPerMeter, 'pxPerMeter');
  assertFinite(originX_m, 'originX_m');
  assertFinite(originY_m, 'originY_m');

  const width_m = assertPositive(item.width_m, 'width_m');
  const depth_m = assertPositive(item.depth_m, 'depth_m');
  const height_m = assertPositive(item.height_m, 'height_m');
  const z_m = assertFinite(item.z_m, 'z_m');
  const rotation_deg = normalizeZero(assertFinite(item.rotation_deg, 'rotation_deg'));

  const cx_px = metersToPixel(item.x_m, pxPerMeter, originX_m);
  const cy_px = metersToPixel(item.y_m, pxPerMeter, originY_m);
  const width_px = width_m * pxPerMeter;
  const depth_px = depth_m * pxPerMeter;

  return {
    cx_px,
    cy_px,
    width_px,
    depth_px,
    left_px: cx_px - width_px / 2,
    top_px: cy_px - depth_px / 2,
    rotation_deg,
    z_m,
    height_m,
  };
}

export function getRotatedItemAabb2D(
  item: Pick<SpatialLayoutItem, 'x_m' | 'y_m' | 'width_m' | 'depth_m' | 'rotation_deg'>,
): RotatedAabb2D {
  const cx = assertFinite(item.x_m, 'x_m');
  const cy = assertFinite(item.y_m, 'y_m');
  const hw = assertPositive(item.width_m, 'width_m') / 2;
  const hd = assertPositive(item.depth_m, 'depth_m') / 2;
  const rad = degreesToRadians(assertFinite(item.rotation_deg, 'rotation_deg'));
  const cos = Math.abs(Math.cos(rad));
  const sin = Math.abs(Math.sin(rad));
  const halfExtentX = hw * cos + hd * sin;
  const halfExtentY = hw * sin + hd * cos;

  return {
    minX: cx - halfExtentX,
    maxX: cx + halfExtentX,
    minY: cy - halfExtentY,
    maxY: cy + halfExtentY,
  };
}

interface OrientedBox2D {
  cx: number;
  cy: number;
  hw: number;
  hd: number;
  ux: number;
  uy: number;
  vx: number;
  vy: number;
}

function toOrientedBox2D(
  item: Pick<SpatialLayoutItem, 'x_m' | 'y_m' | 'width_m' | 'depth_m' | 'rotation_deg'>,
): OrientedBox2D {
  const cx = assertFinite(item.x_m, 'x_m');
  const cy = assertFinite(item.y_m, 'y_m');
  const hw = assertPositive(item.width_m, 'width_m') / 2;
  const hd = assertPositive(item.depth_m, 'depth_m') / 2;
  const rad = degreesToRadians(assertFinite(item.rotation_deg, 'rotation_deg'));
  const cos = Math.cos(rad);
  const sin = Math.sin(rad);

  return {
    cx,
    cy,
    hw,
    hd,
    ux: cos,
    uy: sin,
    vx: -sin,
    vy: cos,
  };
}

function obbOverlap2D(a: OrientedBox2D, b: OrientedBox2D, epsilon: number): boolean {
  const dx = b.cx - a.cx;
  const dy = b.cy - a.cy;

  const axes: Array<[number, number]> = [
    [a.ux, a.uy],
    [a.vx, a.vy],
    [b.ux, b.uy],
    [b.vx, b.vy],
  ];

  for (const [ax, ay] of axes) {
    const centerDist = Math.abs(dx * ax + dy * ay);
    const projA =
      a.hw * Math.abs(a.ux * ax + a.uy * ay) +
      a.hd * Math.abs(a.vx * ax + a.vy * ay);
    const projB =
      b.hw * Math.abs(b.ux * ax + b.uy * ay) +
      b.hd * Math.abs(b.vx * ax + b.vy * ay);

    if (projA + projB - centerDist <= epsilon) {
      return false;
    }
  }

  return true;
}

/**
 * Detect 3D spatial collisions across collidable layout items using rotated 2D footprint
 * overlap plus Z-interval overlap. Disjoint Z intervals (vertical stacking) do not collide.
 */
export function detectSpatialCollisions2D(
  items: readonly SpatialLayoutItem[],
  epsilon = 1e-6,
): SpatialCollision[] {
  const collidable = items.filter((item) => COLLIDABLE_ITEM_TYPES.has(item.item_type));
  const boxes = collidable.map((item) => ({
    item,
    aabb: getRotatedItemAabb2D(item),
    obb: toOrientedBox2D(item),
    zMin: assertFinite(item.z_m, 'z_m'),
    zMax: item.z_m + assertPositive(item.height_m, 'height_m'),
  }));

  const collisions: SpatialCollision[] = [];

  for (let i = 0; i < boxes.length; i += 1) {
    const a = boxes[i];
    for (let j = i + 1; j < boxes.length; j += 1) {
      const b = boxes[j];

      const zOverlap = Math.min(a.zMax, b.zMax) - Math.max(a.zMin, b.zMin);
      if (zOverlap <= epsilon) {
        continue;
      }

      // Quick rotated-AABB broadphase before exact 2D oriented box check.
      const aabbOverlapX = Math.min(a.aabb.maxX, b.aabb.maxX) - Math.max(a.aabb.minX, b.aabb.minX);
      const aabbOverlapY = Math.min(a.aabb.maxY, b.aabb.maxY) - Math.max(a.aabb.minY, b.aabb.minY);
      if (aabbOverlapX <= epsilon || aabbOverlapY <= epsilon) {
        continue;
      }

      if (!obbOverlap2D(a.obb, b.obb, epsilon)) {
        continue;
      }

      collisions.push({
        item_a_id: a.item.id,
        item_b_id: b.item.id,
        item_a_label: a.item.label,
        item_b_label: b.item.label,
        reason: '2D footprint and Z elevation interval overlap',
        overlap_xy: true,
        overlap_z: true,
        z_a_range: [a.zMin, a.zMax],
        z_b_range: [b.zMin, b.zMax],
      });
    }
  }

  return collisions;
}

export interface Spatial3DOverrideRackPose {
  position: [number, number, number];
  facing: 1 | -1;
  rotationY: number;
  mountSurface: MountSurface;
  zBottomM: number;
}

export interface Spatial3DOverrideEquipment {
  id: string;
  kind: 'crac' | 'pdu' | 'ups' | 'column' | 'odf';
  label: string;
  position: [number, number, number];
  width: number;
  depth: number;
  height: number;
  rotationY: number;
}

export interface Spatial3DOverrideUnboundRack {
  id: string;
  label: string;
  position: [number, number, number];
  facing: 1 | -1;
  rotationY: number;
  width: number;
  depth: number;
  height: number;
  mountSurface: MountSurface;
  zBottomM: number;
}

export interface Spatial3DOverrides {
  rackPosById: Record<string, Spatial3DOverrideRackPose>;
  unboundRackItems: Spatial3DOverrideUnboundRack[];
  equipmentItems: Spatial3DOverrideEquipment[];
  planWidthM: number;
  planDepthM: number;
  planName: string;
}

/**
 * Derive centered Three.js 3D rack poses and room equipment items from a saved 2D spatial layout.
 * Preserves z_m vertical elevation (pillar/wall mounted racks) relative to floor Y=0.
 */
export function buildSpatial3DOverrides(layout: SpatialPlanLayout | null | undefined): Spatial3DOverrides {
  const rackPosById: Record<string, Spatial3DOverrideRackPose> = {};
  const unboundRackItems: Spatial3DOverrideUnboundRack[] = [];
  const equipmentItems: Spatial3DOverrideEquipment[] = [];
  if (!layout || !layout.plan) {
    return { rackPosById, unboundRackItems, equipmentItems, planWidthM: 12, planDepthM: 10, planName: '' };
  }

  const planWidthM = layout.plan.width_m > 0 ? layout.plan.width_m : 12;
  const planDepthM = layout.plan.depth_m > 0 ? layout.plan.depth_m : 10;
  const planName = layout.plan.name || '';
  const itemsList = Array.isArray(layout.items) ? layout.items : [];

  const originX = Number.isFinite(layout.plan.origin_x_m) ? layout.plan.origin_x_m : 0;
  const originY = Number.isFinite(layout.plan.origin_y_m) ? layout.plan.origin_y_m : 0;
  const centerX = originX + planWidthM / 2;
  const centerZ = originY + planDepthM / 2;

  for (const item of itemsList) {
    const pose = spatialItemTo3D(item);
    const centeredX = normalizeZero(pose.x - centerX);
    const centeredZ = normalizeZero(pose.z - centerZ);
    const facing: 1 | -1 = Math.cos(pose.rotation_y_rad) >= 0 ? 1 : -1;

    if (item.item_type === 'rack') {
      if (item.rack_id) {
        // Three.js rack fleet placements use floor-bottom Y (0 for floor racks, z_m for elevated wall/pillar racks).
        rackPosById[item.rack_id] = {
          position: [centeredX, normalizeZero(item.z_m), centeredZ],
          facing,
          rotationY: pose.rotation_y_rad,
          mountSurface: item.mount_surface,
          zBottomM: normalizeZero(item.z_m),
        };
      } else {
        unboundRackItems.push({
          id: item.id,
          label: item.label || item.id,
          position: [centeredX, normalizeZero(item.z_m), centeredZ],
          facing,
          rotationY: pose.rotation_y_rad,
          width: pose.width_m,
          depth: pose.depth_m,
          height: pose.height_m,
          mountSurface: item.mount_surface,
          zBottomM: normalizeZero(item.z_m),
        });
      }
      continue;
    }

    if (
      item.item_type === 'crac' ||
      item.item_type === 'pdu' ||
      item.item_type === 'ups' ||
      item.item_type === 'column' ||
      item.item_type === 'odf'
    ) {
      equipmentItems.push({
        id: item.id,
        kind: item.item_type,
        label: item.label,
        position: [centeredX, normalizeZero(item.z_m), centeredZ],
        width: pose.width_m,
        depth: pose.depth_m,
        height: pose.height_m,
        rotationY: pose.rotation_y_rad,
      });
    }
  }

  return { rackPosById, unboundRackItems, equipmentItems, planWidthM, planDepthM, planName };
}
