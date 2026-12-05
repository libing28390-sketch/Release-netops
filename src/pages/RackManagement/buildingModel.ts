import type { RackSummary } from './types';
import { locationTypeLabel } from './spatialTree';
import {
  aggregateHealthStatus,
  deriveRackHealthStatus,
  type SiteHealthStatus,
} from './siteGeoResolver';

export type BuildingLayoutSource = 'measured' | 'schematic';
export type BuildingViewMode = 'overview' | 'cutaway' | 'exploded' | 'top';
export type BuildingColorLens = 'standard' | 'capacity' | 'power' | 'alert';
export type BuildingHealthStatus = SiteHealthStatus;

export interface BuildingLocationInput {
  id: string;
  site_id: string;
  parent_id?: string | null;
  location_type: string;
  code?: string;
  name: string;
  width_m?: number;
  depth_m?: number;
  /** Optional measured room polygon; absent implies schematic layout */
  polygon?: Array<[number, number]> | null;
  layout_source?: BuildingLayoutSource;
}

export interface BuildingRackTwinNode {
  id: string;
  name: string;
  locationId: string;
  rack: RackSummary;
  /** Local position inside the room footprint (centered at 0,0) */
  x: number;
  z: number;
  /** Facing orientation in radians around Y axis (0 = +Z, Math.PI = -Z) */
  rotationY: number;
  rowIndex: number;
  colIndex: number;
  width: number;
  depth: number;
  usedU: number;
  totalU: number;
  uUtilizationPct: number | null;
  ratedPowerW: number | null;
  measuredPowerW: number | null;
  /** Convenience numeric alias (measuredPowerW ?? 0) */
  powerW: number;
  offlineCount: number;
  healthStatus: BuildingHealthStatus;
  alerting: boolean;
}

export interface BuildingRoomTwinNode {
  id: string;
  locationId: string;
  name: string;
  locationType: string;
  typeLabel: string;
  layoutSource: BuildingLayoutSource;
  rackCount: number;
  deviceCount: number;
  usedU: number;
  totalU: number;
  uUtilizationPct: number | null;
  ratedPowerW: number | null;
  measuredPowerW: number | null;
  /** Convenience numeric alias (measuredPowerW ?? 0) */
  powerW: number;
  offlineCount: number;
  healthStatus: BuildingHealthStatus;
  alerting: boolean;
  /** Local footprint inside the floor slab (centered at 0,0) */
  x: number;
  z: number;
  width: number;
  depth: number;
  racks: RackSummary[];
  /** Deterministic per-rack 3D/2D layout nodes inside this room */
  rackNodes: BuildingRackTwinNode[];
}

export interface BuildingFloorTwinNode {
  id: string;
  locationId: string | null;
  label: string;
  sortOrder: number;
  levelIndex: number;
  rackCount: number;
  deviceCount: number;
  usedU: number;
  totalU: number;
  uUtilizationPct: number | null;
  ratedPowerW: number | null;
  measuredPowerW: number | null;
  /** Convenience numeric alias (measuredPowerW ?? 0) */
  powerW: number;
  offlineCount: number;
  healthStatus: BuildingHealthStatus;
  alerting: boolean;
  rooms: BuildingRoomTwinNode[];
}

export interface BuildingTwinModel {
  siteId: string | null;
  buildingId: string | null;
  layoutSource: BuildingLayoutSource;
  title: string;
  subtitle: string;
  slabWidth: number;
  slabDepth: number;
  floors: BuildingFloorTwinNode[];
  totalRacks: number;
  totalDevices: number;
  totalRatedPowerW: number | null;
  totalMeasuredPowerW: number | null;
  /** Convenience numeric alias (totalMeasuredPowerW ?? 0) */
  totalPowerW: number;
  totalUsedU: number;
  totalCapacityU: number;
  uUtilizationPct: number | null;
  healthStatus: BuildingHealthStatus;
  alertRoomCount: number;
}

/**
 * BLD-006: Single-floor buildings default to 'cutaway' so internal rooms & racks
 * are immediately visible without roof obstruction; multi-floor buildings default to 'overview'.
 */
export function resolveDefaultBuildingViewMode(floorCount: number): BuildingViewMode {
  return floorCount <= 1 ? 'cutaway' : 'overview';
}

/**
 * BLD-006: Exploded floor stack is only meaningful when a building has 2+ floors.
 */
export function canExplodeBuilding(floorCount: number): boolean {
  return floorCount > 1;
}

/**
 * Parse natural floor order from names like "B2", "B1", "1F", "2楼", "10F", "地下1层".
 */
export function parseFloorOrder(name: string): number {
  const s = (name || '').trim().toUpperCase();
  const basementMatch = s.match(/(?:^|\s|-)B(\d+)/) || s.match(/地下\s*(\d+)/);
  if (basementMatch) {
    return -Number.parseInt(basementMatch[1], 10);
  }
  const floorMatch = s.match(/(-?\d+)\s*(?:F|L|楼|层)/) || s.match(/^(-?\d+)$/);
  if (floorMatch) {
    return Number.parseInt(floorMatch[1], 10);
  }
  return 1;
}

function round3(v: number): number {
  return Math.round(v * 1000) / 1000;
}

function calcUtilizationPct(usedU: number, totalU: number): number | null {
  if (totalU <= 0) return null;
  const pct = (usedU / totalU) * 100;
  return Math.min(100, Math.round(pct * 10) / 10);
}

function readRackRatedPowerW(rack: RackSummary): number | null {
  const raw =
    typeof rack.power_capacity_watts === 'number'
      ? rack.power_capacity_watts
      : typeof rack.power_capacity_w === 'number'
        ? rack.power_capacity_w
        : null;
  if (raw !== null && Number.isFinite(raw) && raw > 0) {
    return raw;
  }
  return null;
}

function readRackMeasuredPowerW(rack: RackSummary): number | null {
  const raw =
    typeof rack.power_used_watts === 'number'
      ? rack.power_used_watts
      : typeof rack.current_power_w === 'number'
        ? rack.current_power_w
        : null;
  if (raw !== null && Number.isFinite(raw) && raw > 0) {
    return raw;
  }
  return null;
}

function sumNullablePower(values: Array<number | null>): number | null {
  let sum = 0;
  let hasAny = false;
  for (let i = 0; i < values.length; i++) {
    const v = values[i];
    if (v !== null) {
      sum += v;
      hasAny = true;
    }
  }
  return hasAny ? sum : null;
}

function resolveRoomLayoutSource(loc: BuildingLocationInput): BuildingLayoutSource {
  if (loc.layout_source === 'measured') return 'measured';
  if (Array.isArray(loc.polygon) && loc.polygon.length >= 3) return 'measured';
  return 'schematic';
}

function compareStringsFast(a: string, b: string): number {
  if (a === b) return 0;
  return a < b ? -1 : 1;
}

function collectSubtreeIds(
  rootId: string,
  childrenByParent: Map<string, BuildingLocationInput[]>,
): Set<string> {
  const out = new Set<string>([rootId]);
  const queue = [rootId];
  let head = 0;
  while (head < queue.length) {
    const cur = queue[head++];
    const kids = childrenByParent.get(cur);
    if (!kids) continue;
    for (let i = 0; i < kids.length; i++) {
      const k = kids[i];
      if (!out.has(k.id)) {
        out.add(k.id);
        queue.push(k.id);
      }
    }
  }
  return out;
}

/**
 * Deterministically pack racks into clean rows & hot/cold aisles inside a room footprint.
 * Coordinates are local to the room center (0, 0) and guaranteed to remain inside the room bounds.
 */
function packRacksInRoom(
  racks: RackSummary[],
  roomWidth: number,
  roomDepth: number,
  locationId: string,
): BuildingRackTwinNode[] {
  const n = racks.length;
  if (n === 0) return [];

  const sorted =
    n > 1
      ? [...racks].sort(
          (a, b) =>
            compareStringsFast(a.row || '', b.row || '') ||
            compareStringsFast(a.name || '', b.name || '') ||
            compareStringsFast(a.id || '', b.id || ''),
        )
      : racks;

  const padX = Math.min(0.45, roomWidth * 0.1);
  const padZ = Math.min(0.45, roomDepth * 0.1);
  const usableW = Math.max(0.6, roomWidth - padX * 2);
  const usableD = Math.max(0.6, roomDepth - padZ * 2);

  const aspect = usableW / Math.max(0.5, usableD);
  const cols = Math.max(1, Math.min(n, Math.ceil(Math.sqrt(n * aspect * 1.4))));
  const rows = Math.ceil(n / cols);

  const gapX = cols > 1 ? Math.min(0.14, (usableW * 0.18) / (cols - 1)) : 0;
  const rackW = Math.min(0.65, (usableW - gapX * (cols - 1)) / cols);

  const gapZ = rows > 1 ? Math.min(0.75, (usableD * 0.35) / (rows - 1)) : 0;
  const rackD = Math.min(0.95, (usableD - gapZ * (rows - 1)) / rows);

  const totalSpanD = rows * rackD + (rows - 1) * gapZ;
  const startZ = -totalSpanD / 2 + rackD / 2;

  const out: BuildingRackTwinNode[] = new Array(n);
  for (let idx = 0; idx < n; idx++) {
    const rack = sorted[idx];
    const rowIndex = Math.floor(idx / cols);
    const colIndex = idx % cols;
    const rowCount = rowIndex === rows - 1 ? n - rowIndex * cols : cols;
    const rowSpanW = rowCount * rackW + (rowCount - 1) * gapX;
    const startX = -rowSpanW / 2 + rackW / 2;

    const usedU = Math.max(0, rack.used_u || 0);
    const totalU = Math.max(0, rack.total_u ?? 0);
    const ratedPowerW = readRackRatedPowerW(rack);
    const measuredPowerW = readRackMeasuredPowerW(rack);
    const offlineCount = rack.offline_device_count || 0;
    const healthStatus = deriveRackHealthStatus(rack);
    const alerting = healthStatus === 'critical' || healthStatus === 'warning';

    out[idx] = {
      id: rack.id,
      name: rack.name,
      locationId,
      rack,
      x: round3(startX + colIndex * (rackW + gapX)),
      z: round3(startZ + rowIndex * (rackD + gapZ)),
      rotationY: rows > 1 && rowIndex % 2 === 1 ? Math.PI : 0,
      rowIndex,
      colIndex,
      width: round3(rackW),
      depth: round3(rackD),
      usedU,
      totalU,
      uUtilizationPct: calcUtilizationPct(usedU, totalU),
      ratedPowerW,
      measuredPowerW,
      powerW: measuredPowerW ?? 0,
      offlineCount,
      healthStatus,
      alerting,
    };
  }
  return out;
}

type UnpackedRoomNode = Omit<
  BuildingRoomTwinNode,
  'x' | 'z' | 'width' | 'depth' | 'rackNodes'
>;

function packRoomsOnSlab(
  rooms: UnpackedRoomNode[],
  slabWidth: number,
  slabDepth: number,
): BuildingRoomTwinNode[] {
  const n = rooms.length;
  if (n === 0) return [];
  const marginX = 1.1;
  const marginZ = 1.0;
  const usableW = Math.max(4, slabWidth - marginX * 2);
  const usableD = Math.max(3, slabDepth - marginZ * 2);
  const cols = Math.min(n, n <= 2 ? n : Math.ceil(Math.sqrt(n * 1.35)));
  const rows = Math.ceil(n / cols);
  const gap = 0.7;
  const cellW = Math.max(1.8, (usableW - gap * (cols - 1)) / cols);
  const cellD = Math.max(1.6, (usableD - gap * (rows - 1)) / rows);
  const width = round3(cellW);
  const depth = round3(cellD);
  const totalSpanD = rows * cellD + (rows - 1) * gap;
  const startZ = -totalSpanD / 2 + cellD / 2;

  return rooms.map((rm, idx) => {
    const col = idx % cols;
    const row = Math.floor(idx / cols);
    const rowCount = row === rows - 1 ? n - row * cols : cols;
    const rowSpanW = rowCount * cellW + (rowCount - 1) * gap;
    const startX = -rowSpanW / 2 + cellW / 2;
    const rackNodes = packRacksInRoom(rm.racks, width, depth, rm.locationId);
    return {
      ...rm,
      x: round3(startX + col * (cellW + gap)),
      z: round3(startZ + row * (cellD + gap)),
      width,
      depth,
      rackNodes,
    };
  });
}

export interface BuildingScopeOption {
  id: string;
  siteId: string;
  siteName: string;
  buildingId: string | null;
  label: string;
  rackCount: number;
  floorCount: number;
}

/**
 * Enumerate independent building scopes (never mixing different sites or buildings into one stack).
 * - Each explicit `building` node becomes its own scope.
 * - Any site with locations outside a `building` node becomes a site-level building scope.
 */
export function listBuildingScopes(params: {
  locations: BuildingLocationInput[];
  racks: RackSummary[];
  selectedSiteId?: string;
  siteNameById?: Map<string, string>;
  zh?: boolean;
}): BuildingScopeOption[] {
  const { locations, racks, selectedSiteId, siteNameById, zh = true } = params;
  const filteredLocs = selectedSiteId
    ? locations.filter((l) => l.site_id === selectedSiteId)
    : locations;

  const locById = new Map<string, BuildingLocationInput>();
  const childrenByParent = new Map<string, BuildingLocationInput[]>();
  for (const loc of filteredLocs) {
    locById.set(loc.id, loc);
    if (loc.parent_id) {
      const list = childrenByParent.get(loc.parent_id) || [];
      list.push(loc);
      childrenByParent.set(loc.parent_id, list);
    }
  }

  const rackCountByLocId = new Map<string, number>();
  const seenRackIds = new Set<string>();
  for (const rk of racks) {
    if (rk.id && seenRackIds.has(rk.id)) continue;
    if (rk.id) seenRackIds.add(rk.id);
    if (rk.location_id) {
      rackCountByLocId.set(rk.location_id, (rackCountByLocId.get(rk.location_id) || 0) + 1);
    }
  }

  const scopes: BuildingScopeOption[] = [];
  const coveredLocIds = new Set<string>();

  for (const bldg of filteredLocs) {
    if (bldg.location_type !== 'building') continue;
    const subIds = collectSubtreeIds(bldg.id, childrenByParent);
    let rackCount = 0;
    let floorCount = 0;
    for (const id of subIds) {
      coveredLocIds.add(id);
      rackCount += rackCountByLocId.get(id) || 0;
      if (locById.get(id)?.location_type === 'floor') {
        floorCount += 1;
      }
    }
    const siteName = siteNameById?.get(bldg.site_id) || bldg.site_id;
    scopes.push({
      id: `bldg:${bldg.id}`,
      siteId: bldg.site_id,
      siteName,
      buildingId: bldg.id,
      label: selectedSiteId ? bldg.name : `${siteName} · ${bldg.name}`,
      rackCount,
      floorCount: floorCount || 1,
    });
  }

  const uncoveredBySite = new Map<string, BuildingLocationInput[]>();
  for (const loc of filteredLocs) {
    if (coveredLocIds.has(loc.id)) continue;
    const list = uncoveredBySite.get(loc.site_id) || [];
    list.push(loc);
    uncoveredBySite.set(loc.site_id, list);
  }

  for (const [siteId, siteLocs] of uncoveredBySite.entries()) {
    const siteName = siteNameById?.get(siteId) || siteId || (zh ? '未归属站点' : 'Unassigned');
    let rackCount = 0;
    let floorCount = 0;
    for (const l of siteLocs) {
      rackCount += rackCountByLocId.get(l.id) || 0;
      if (l.location_type === 'floor') floorCount += 1;
    }
    scopes.push({
      id: `site:${siteId}`,
      siteId,
      siteName,
      buildingId: null,
      label: siteName,
      rackCount,
      floorCount: floorCount || 1,
    });
  }

  scopes.sort((a, b) => {
    if (b.rackCount !== a.rackCount) return b.rackCount - a.rackCount;
    return a.label.localeCompare(b.label, 'zh-Hans-CN');
  });

  return scopes;
}

/**
 * Build a unified, traceable multi-floor Building Digital Twin model from live locations and racks.
 * Works seamlessly whether locations are structured as:
 * - Site -> Building -> Floor -> Server Room
 * - Site -> Floor -> Server Room
 * - Site -> Server Room (grouped into 1F cleanly)
 */
export function buildBuildingTwinModel(params: {
  locations: BuildingLocationInput[];
  racks: RackSummary[];
  selectedSiteId?: string;
  selectedLocationId?: string;
  siteNameById?: Map<string, string>;
  zh?: boolean;
}): BuildingTwinModel {
  const { locations, racks, selectedSiteId, selectedLocationId, siteNameById, zh = true } = params;
  const locById = new Map<string, BuildingLocationInput>();
  const childrenByParent = new Map<string, BuildingLocationInput[]>();
  for (let i = 0; i < locations.length; i++) {
    const loc = locations[i];
    locById.set(loc.id, loc);
    if (loc.parent_id) {
      const list = childrenByParent.get(loc.parent_id);
      if (list) list.push(loc);
      else childrenByParent.set(loc.parent_id, [loc]);
    }
  }

  // Determine the building/scope root
  let scopeLocations = locations;
  let title = zh ? '全园区建筑孪生' : 'Campus Building Twin';
  let subtitle = '';
  let siteId: string | null = selectedSiteId || null;
  let buildingId: string | null = null;

  const selectedLoc = selectedLocationId ? locById.get(selectedLocationId) : undefined;
  let buildingRoot: BuildingLocationInput | undefined;
  if (selectedLoc) {
    // Walk up to nearest building ancestor if selected is a floor or room
    let cur: BuildingLocationInput | undefined = selectedLoc;
    const visited = new Set<string>();
    while (cur && !visited.has(cur.id)) {
      visited.add(cur.id);
      if (cur.location_type === 'building') {
        buildingRoot = cur;
        break;
      }
      cur = cur.parent_id ? locById.get(cur.parent_id) : undefined;
    }
  }

  if (buildingRoot) {
    const subIds = collectSubtreeIds(buildingRoot.id, childrenByParent);
    scopeLocations = [];
    for (const id of subIds) {
      const loc = locById.get(id);
      if (loc) scopeLocations.push(loc);
    }
    title = buildingRoot.name;
    subtitle = siteNameById?.get(buildingRoot.site_id) || '';
    siteId = buildingRoot.site_id || siteId;
    buildingId = buildingRoot.id;
  } else if (selectedSiteId) {
    scopeLocations = locations.filter((l) => l.site_id === selectedSiteId);
    title = siteNameById?.get(selectedSiteId) || (zh ? '站点建筑视图' : 'Site Building View');
    subtitle = zh ? '按楼层与空间自动分层' : 'Auto-layered by floor & room';
    siteId = selectedSiteId;
  } else {
    subtitle = zh ? '全站点楼层与机房空间分布' : 'All sites floor & room overview';
    const distinctSiteIds = new Set<string>();
    for (const l of scopeLocations) {
      if (l.site_id) distinctSiteIds.add(l.site_id);
    }
    if (distinctSiteIds.size === 1) {
      siteId = Array.from(distinctSiteIds)[0];
    }
  }

  // Group deduplicated racks by direct location_id
  const racksByLocId = new Map<string, RackSummary[]>();
  const seenRackIds = new Set<string>();
  for (let i = 0; i < racks.length; i++) {
    const rack = racks[i];
    if (rack.id && seenRackIds.has(rack.id)) continue;
    if (rack.id) seenRackIds.add(rack.id);
    if (selectedSiteId && rack.site_id && rack.site_id !== selectedSiteId) continue;
    if (rack.location_id) {
      const list = racksByLocId.get(rack.location_id);
      if (list) list.push(rack);
      else racksByLocId.set(rack.location_id, [rack]);
    }
  }

  const makeRoomNode = (
    loc: BuildingLocationInput,
    assignedRacks: RackSummary[],
  ): UnpackedRoomNode => {
    let usedU = 0;
    let totalU = 0;
    let deviceCount = 0;
    let offlineCount = 0;
    let ratedSum = 0;
    let hasRated = false;
    let measuredSum = 0;
    let hasMeasured = false;
    const rackHealths: BuildingHealthStatus[] = new Array(assignedRacks.length);

    for (let i = 0; i < assignedRacks.length; i++) {
      const r = assignedRacks[i];
      usedU += Math.max(0, r.used_u || 0);
      totalU += Math.max(0, r.total_u ?? 0);
      deviceCount += r.device_count || 0;
      offlineCount += r.offline_device_count || 0;

      const rated = readRackRatedPowerW(r);
      if (rated !== null) {
        ratedSum += rated;
        hasRated = true;
      }
      const measured = readRackMeasuredPowerW(r);
      if (measured !== null) {
        measuredSum += measured;
        hasMeasured = true;
      }
      rackHealths[i] = deriveRackHealthStatus(r);
    }

    const ratedPowerW = hasRated ? ratedSum : null;
    const measuredPowerW = hasMeasured ? measuredSum : null;
    const healthStatus = aggregateHealthStatus(rackHealths);
    const alerting = healthStatus === 'critical' || healthStatus === 'warning';

    return {
      id: `rm-${loc.id}`,
      locationId: loc.id,
      name: loc.name,
      locationType: loc.location_type,
      typeLabel: locationTypeLabel(loc.location_type, zh),
      layoutSource: resolveRoomLayoutSource(loc),
      rackCount: assignedRacks.length,
      deviceCount,
      usedU,
      totalU,
      uUtilizationPct: calcUtilizationPct(usedU, totalU),
      ratedPowerW,
      measuredPowerW,
      powerW: measuredPowerW ?? 0,
      offlineCount,
      healthStatus,
      alerting,
      racks: assignedRacks,
    };
  };

  // Identify floor nodes in scope
  const scopeIdSet = new Set(scopeLocations.map((l) => l.id));
  const floorLocs = scopeLocations.filter((l) => l.location_type === 'floor');
  const rawFloors: Array<{
    id: string;
    locationId: string | null;
    label: string;
    sortOrder: number;
    rooms: UnpackedRoomNode[];
  }> = [];

  const assignedRoomIds = new Set<string>();

  for (const fl of floorLocs) {
    const flSubIds = collectSubtreeIds(fl.id, childrenByParent);
    flSubIds.delete(fl.id);
    const roomNodes: UnpackedRoomNode[] = [];
    for (const id of flSubIds) {
      if (!scopeIdSet.has(id)) continue;
      const rm = locById.get(id);
      if (!rm || rm.location_type === 'floor' || rm.location_type === 'building') continue;
      assignedRoomIds.add(rm.id);
      roomNodes.push(makeRoomNode(rm, racksByLocId.get(rm.id) || []));
    }
    // If the floor itself directly owns racks or has no child rooms, represent the floor directly as a room bay
    const directFloorRacks = racksByLocId.get(fl.id) || [];
    if (directFloorRacks.length > 0 || roomNodes.length === 0) {
      assignedRoomIds.add(fl.id);
      const selfBay = makeRoomNode(fl, directFloorRacks);
      if (roomNodes.length === 0) {
        selfBay.name = zh ? `${fl.name} · 整层空间` : `${fl.name} · Floor Area`;
      }
      roomNodes.push(selfBay);
    }
    rawFloors.push({
      id: `fl-${fl.id}`,
      locationId: fl.id,
      label: fl.name,
      sortOrder: parseFloorOrder(fl.name),
      rooms: roomNodes,
    });
  }

  // Remaining rooms not under any explicit floor (e.g. direct server_room under site or building)
  const orphanRooms = scopeLocations.filter(
    (l) =>
      !assignedRoomIds.has(l.id) &&
      l.location_type !== 'building' &&
      l.location_type !== 'floor',
  );
  if (orphanRooms.length > 0) {
    const orphanRoomNodes = orphanRooms.map((rm) => makeRoomNode(rm, racksByLocId.get(rm.id) || []));
    const existingGroundFloor = rawFloors.find(
      (rf) => rf.sortOrder === 1 || rf.label.trim().toUpperCase() === '1F',
    );
    if (existingGroundFloor) {
      // Replace empty placeholder self-bay if the explicit 1F floor previously had no child rooms or racks
      if (
        existingGroundFloor.rooms.length === 1 &&
        existingGroundFloor.locationId &&
        existingGroundFloor.rooms[0].locationId === existingGroundFloor.locationId &&
        existingGroundFloor.rooms[0].rackCount === 0
      ) {
        existingGroundFloor.rooms = orphanRoomNodes;
      } else {
        existingGroundFloor.rooms.push(...orphanRoomNodes);
      }
    } else {
      rawFloors.push({
        id: 'fl-ground-default',
        locationId: null,
        label: '1F',
        sortOrder: 1,
        rooms: orphanRoomNodes,
      });
    }
  }

  rawFloors.sort(
    (a, b) => a.sortOrder - b.sortOrder || a.label.localeCompare(b.label, 'zh-Hans-CN'),
  );

  const maxRoomsOnFloor = Math.max(1, ...rawFloors.map((f) => f.rooms.length));
  const slabWidth = Math.max(14, Math.min(22, 10 + maxRoomsOnFloor * 2.4));
  const slabDepth = Math.max(9.5, Math.min(14, 8 + Math.ceil(maxRoomsOnFloor / 3) * 1.8));

  const floors: BuildingFloorTwinNode[] = rawFloors.map((rf, levelIndex) => {
    const packedRooms = packRoomsOnSlab(rf.rooms, slabWidth, slabDepth);
    const rackCount = packedRooms.reduce((s, r) => s + r.rackCount, 0);
    const deviceCount = packedRooms.reduce((s, r) => s + r.deviceCount, 0);
    const usedU = packedRooms.reduce((s, r) => s + r.usedU, 0);
    const totalU = packedRooms.reduce((s, r) => s + r.totalU, 0);
    const ratedPowerW = sumNullablePower(packedRooms.map((r) => r.ratedPowerW));
    const measuredPowerW = sumNullablePower(packedRooms.map((r) => r.measuredPowerW));
    const offlineCount = packedRooms.reduce((s, r) => s + r.offlineCount, 0);
    const healthStatus = aggregateHealthStatus(packedRooms.map((r) => r.healthStatus));
    const alerting = healthStatus === 'critical' || healthStatus === 'warning';
    return {
      id: rf.id,
      locationId: rf.locationId,
      label: rf.label,
      sortOrder: rf.sortOrder,
      levelIndex,
      rackCount,
      deviceCount,
      usedU,
      totalU,
      uUtilizationPct: calcUtilizationPct(usedU, totalU),
      ratedPowerW,
      measuredPowerW,
      powerW: measuredPowerW ?? 0,
      offlineCount,
      healthStatus,
      alerting,
      rooms: packedRooms,
    };
  });

  const totalRacks = floors.reduce((s, f) => s + f.rackCount, 0);
  const totalDevices = floors.reduce((s, f) => s + f.deviceCount, 0);
  const totalRatedPowerW = sumNullablePower(floors.map((f) => f.ratedPowerW));
  const totalMeasuredPowerW = sumNullablePower(floors.map((f) => f.measuredPowerW));
  const totalUsedU = floors.reduce((s, f) => s + f.usedU, 0);
  const totalCapacityU = floors.reduce((s, f) => s + f.totalU, 0);
  const healthStatus = aggregateHealthStatus(floors.map((f) => f.healthStatus));
  const alertRoomCount = floors.reduce(
    (s, f) => s + f.rooms.filter((r) => r.alerting).length,
    0,
  );

  const allRooms = floors.flatMap((f) => f.rooms);
  const layoutSource: BuildingLayoutSource =
    allRooms.length > 0 && allRooms.every((r) => r.layoutSource === 'measured')
      ? 'measured'
      : 'schematic';

  return {
    siteId,
    buildingId,
    layoutSource,
    title,
    subtitle,
    slabWidth,
    slabDepth,
    floors,
    totalRacks,
    totalDevices,
    totalRatedPowerW,
    totalMeasuredPowerW,
    totalPowerW: totalMeasuredPowerW ?? 0,
    totalUsedU,
    totalCapacityU,
    uUtilizationPct: calcUtilizationPct(totalUsedU, totalCapacityU),
    healthStatus,
    alertRoomCount,
  };
}
