export type PlanKind = 'room' | 'floor' | 'campus';

export type LayoutItemType =
  | 'rack'
  | 'odf'
  | 'crac'
  | 'pdu'
  | 'ups'
  | 'battery'
  | 'column'
  | 'door'
  | 'wall'
  | 'fire'
  | 'console'
  | 'hotspot'
  | 'asset'
  | 'fiber_tray';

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
  'battery',
  'column',
  'fire',
  'console',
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

export interface AutoPlacementCandidate {
  item_type: LayoutItemType;
  width_m: number;
  depth_m: number;
  height_m: number;
  z_m: number;
  rotation_deg?: number;
  mount_surface?: MountSurface;
}

export interface AutoPlacementResult {
  x_m: number;
  y_m: number;
  foundFreeSlot: boolean;
}

/**
 * Find the next orderly, collision-free (x_m, y_m) position inside a 2D spatial plan.
 * Pass 1 scans left-to-right, row-by-row with neat aisle spacing; Pass 2 falls back
 * to a fine grid scan to utilize any remaining open pocket before reporting full.
 */
export function findCollisionFreePosition(
  plan: Pick<SpatialPlan, 'width_m' | 'depth_m' | 'origin_x_m' | 'origin_y_m'> | null | undefined,
  existingItems: readonly SpatialLayoutItem[],
  candidate: AutoPlacementCandidate,
  gridStepM = 0.25,
): AutoPlacementResult {
  const planW = plan && plan.width_m > 0 ? plan.width_m : 12;
  const planD = plan && plan.depth_m > 0 ? plan.depth_m : 10;
  const originX = plan && Number.isFinite(plan.origin_x_m) ? plan.origin_x_m : 0;
  const originY = plan && Number.isFinite(plan.origin_y_m) ? plan.origin_y_m : 0;
  const step = Number.isFinite(gridStepM) && gridStepM > 0 ? gridStepM : 0.25;

  const w = Math.max(0.1, Number(candidate.width_m) || 0.6);
  const d = Math.max(0.1, Number(candidate.depth_m) || 1.0);
  const h = Math.max(0.05, Number(candidate.height_m) || 2.0);
  const z = Number.isFinite(candidate.z_m) ? candidate.z_m : 0;
  const rot = Number.isFinite(candidate.rotation_deg) ? Number(candidate.rotation_deg) : 0;

  const padX = Math.min(0.6, Math.max(0.15, (planW - w) * 0.08));
  const padY = Math.min(0.6, Math.max(0.15, (planD - d) * 0.08));
  const minX = originX + w / 2 + padX;
  const maxX = originX + planW - w / 2 - padX;
  const minY = originY + d / 2 + padY;
  const maxY = originY + planD - d / 2 - padY;

  const safeCenterX = snapMetersToGrid(originX + planW / 2, step);
  const safeCenterY = snapMetersToGrid(originY + planD / 2, step);
  const isCollidable = COLLIDABLE_ITEM_TYPES.has(candidate.item_type);

  const collidableExisting = isCollidable
    ? existingItems
        .filter((it) => COLLIDABLE_ITEM_TYPES.has(it.item_type))
        .map((it) => ({
          item: it,
          aabb: getRotatedItemAabb2D(it),
          obb: toOrientedBox2D(it),
          zMin: it.z_m,
          zMax: it.z_m + it.height_m,
        }))
    : [];

  const sameTypeExisting = !isCollidable
    ? existingItems.filter((it) => it.item_type === candidate.item_type)
    : [];

  const hasConflict = (x: number, y: number, extraGapM: number): boolean => {
    if (!isCollidable) {
      return sameTypeExisting.some(
        (it) => Math.abs(it.x_m - x) < 0.35 && Math.abs(it.y_m - y) < 0.35,
      );
    }
    const trial: SpatialLayoutItem = {
      id: '__trial__',
      item_type: candidate.item_type,
      label: '__trial__',
      x_m: x,
      y_m: y,
      z_m: z,
      width_m: w + extraGapM,
      depth_m: d + extraGapM,
      height_m: h,
      rotation_deg: rot,
      mount_surface: candidate.mount_surface ?? 'floor',
    };
    const trialAabb = getRotatedItemAabb2D(trial);
    const trialObb = toOrientedBox2D(trial);
    const zMin = z;
    const zMax = z + h;

    for (const ex of collidableExisting) {
      if (Math.min(zMax, ex.zMax) - Math.max(zMin, ex.zMin) <= 1e-6) continue;
      if (
        Math.min(trialAabb.maxX, ex.aabb.maxX) - Math.max(trialAabb.minX, ex.aabb.minX) <= 1e-6 ||
        Math.min(trialAabb.maxY, ex.aabb.maxY) - Math.max(trialAabb.minY, ex.aabb.minY) <= 1e-6
      ) {
        continue;
      }
      if (obbOverlap2D(trialObb, ex.obb, 1e-6)) {
        return true;
      }
    }
    return false;
  };

  const clampInside = (val: number, lo: number, hi: number): number => {
    if (lo > hi) return (lo + hi) / 2;
    return Math.max(lo, Math.min(hi, val));
  };

  const scanGrid = (stepX: number, stepY: number, extraGapM: number): AutoPlacementResult | null => {
    const startX = minX <= maxX ? minX : originX + planW / 2;
    const endX = minX <= maxX ? maxX : originX + planW / 2;
    const startY = minY <= maxY ? minY : originY + planD / 2;
    const endY = minY <= maxY ? maxY : originY + planD / 2;

    for (let y = startY; y <= endY + 1e-6; y += stepY) {
      for (let x = startX; x <= endX + 1e-6; x += stepX) {
        const sx = clampInside(snapMetersToGrid(x, step), originX + w / 2, originX + planW - w / 2);
        const sy = clampInside(snapMetersToGrid(y, step), originY + d / 2, originY + planD - d / 2);
        if (!hasConflict(sx, sy, extraGapM)) {
          return { x_m: normalizeZero(sx), y_m: normalizeZero(sy), foundFreeSlot: true };
        }
      }
    }
    return null;
  };

  const snapUp = (v: number) => Math.max(step, Math.ceil(v / step) * step);
  const isCabinet = candidate.item_type === 'rack' || candidate.item_type === 'odf';

  // Pass 1: Orderly row-aligned placement (racks get clean 1.2m aisle spacing between rows)
  const orderlyStepX = snapUp(isCabinet ? w + 0.25 : w + 0.35);
  const orderlyStepY = snapUp(isCabinet ? d + 1.2 : d + 0.45);
  const pass1 = scanGrid(orderlyStepX, orderlyStepY, isCollidable ? 0.08 : 0);
  if (pass1) return pass1;

  // Pass 2: Fine grid scan to find any remaining collision-free pocket
  const fineStep = Math.max(0.25, step);
  const pass2 = scanGrid(fineStep, fineStep, 0);
  if (pass2) return pass2;

  return { x_m: safeCenterX, y_m: safeCenterY, foundFreeSlot: false };
}

export interface Spatial3DOverrideRackPose {
  position: [number, number, number];
  facing: 1 | -1;
  rotationY: number;
  mountSurface: MountSurface;
  zBottomM: number;
}

export type SpatialFacilityKind = Exclude<LayoutItemType, 'rack'>;

export interface Spatial3DOverrideEquipment {
  id: string;
  kind: SpatialFacilityKind;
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

  return { rackPosById, unboundRackItems, equipmentItems, planWidthM, planDepthM, planName };
}
