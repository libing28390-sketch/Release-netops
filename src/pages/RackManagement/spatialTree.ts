import type { RackLayout, RackSummary } from './types';

export interface SpatialLocationNode {
  id: string;
  site_id: string;
  parent_id?: string | null;
  location_type: string;
  code: string;
  name: string;
  revision?: number;
}

export interface FlattenedLocationNode {
  loc: SpatialLocationNode;
  depth: number;
  hasChildren: boolean;
  directRackCount: number;
  subtreeRackCount: number;
  descendantIds: string[];
}

export const LOCATION_TYPE_LABELS: Record<string, { zh: string; en: string }> = {
  campus: { zh: '园区', en: 'Campus' },
  building: { zh: '楼宇/车间', en: 'Building' },
  floor: { zh: '楼层', en: 'Floor' },
  server_room: { zh: '机房/设备间', en: 'Room' },
  telecom_closet: { zh: '弱电间', en: 'Closet' },
  workshop: { zh: '车间', en: 'Workshop' },
  workshop_zone: { zh: '车间工区', en: 'Workshop Zone' },
  zone: { zh: '区域', en: 'Zone' },
  column: { zh: '车间立柱', en: 'Column' },
  pillar_station: { zh: '车间立柱', en: 'Pillar' },
  outdoor: { zh: '户外点位', en: 'Outdoor' },
  outdoor_cabinet_site: { zh: '户外点位', en: 'Outdoor' },
  shaft: { zh: '弱电井', en: 'Shaft' },
  manhole: { zh: '人孔/手孔', en: 'Manhole' },
};

const ALERT_DEVICE_STATUSES = new Set(['fault', 'offline', 'error', 'warning', 'degraded']);
const INDUSTRIAL_MOUNT_FORMS = new Set(['pillar_mount', 'wall_mount', 'outdoor_cabinet']);
const INDUSTRIAL_LOCATION_TYPES = new Set([
  'workshop',
  'workshop_zone',
  'column',
  'pillar_station',
  'outdoor',
  'outdoor_cabinet_site',
  'zone',
]);

export function locationTypeLabel(locationType: string, zh = true): string {
  const entry = LOCATION_TYPE_LABELS[locationType];
  if (!entry) return locationType;
  return zh ? entry.zh : entry.en;
}

/**
 * Collect rootId and all descendant IDs in a cycle-safe manner.
 */
export function getDescendantIds(
  locations: SpatialLocationNode[],
  rootId: string,
): Set<string> {
  const result = new Set<string>();
  if (!rootId) return result;
  const childrenByParent = new Map<string, string[]>();
  for (const loc of locations) {
    if (!loc.parent_id) continue;
    const list = childrenByParent.get(loc.parent_id) || [];
    list.push(loc.id);
    childrenByParent.set(loc.parent_id, list);
  }
  const stack = [rootId];
  while (stack.length > 0) {
    const current = stack.pop()!;
    if (result.has(current)) continue;
    result.add(current);
    const children = childrenByParent.get(current);
    if (children) {
      for (const childId of children) {
        if (!result.has(childId)) stack.push(childId);
      }
    }
  }
  return result;
}

/**
 * Build a flattened, ordered, cycle-safe tree list for the Rooms & Spaces sidebar
 * with rolled-up descendant rack counts.
 */
export function buildFlattenedLocationTree(
  locations: SpatialLocationNode[],
  racks: Array<{ location_id?: string | null }>,
  collapsedIds: Set<string>,
  siteFilter?: string,
): FlattenedLocationNode[] {
  const visibleLocs = siteFilter
    ? locations.filter((loc) => loc.site_id === siteFilter)
    : locations;
  if (visibleLocs.length === 0) return [];

  const visibleIdSet = new Set(visibleLocs.map((l) => l.id));
  const directCountByLoc = new Map<string, number>();
  for (const rack of racks) {
    if (!rack.location_id || !visibleIdSet.has(rack.location_id)) continue;
    directCountByLoc.set(
      rack.location_id,
      (directCountByLoc.get(rack.location_id) || 0) + 1,
    );
  }

  const childrenMap = new Map<string, SpatialLocationNode[]>();
  const roots: SpatialLocationNode[] = [];
  for (const loc of visibleLocs) {
    if (loc.parent_id && visibleIdSet.has(loc.parent_id) && loc.parent_id !== loc.id) {
      const bucket = childrenMap.get(loc.parent_id) || [];
      bucket.push(loc);
      childrenMap.set(loc.parent_id, bucket);
    } else {
      roots.push(loc);
    }
  }

  const sortSiblings = (arr: SpatialLocationNode[]) =>
    arr.slice().sort((a, b) => a.name.localeCompare(b.name));

  // Precompute descendantIds & subtreeRackCount bottom-up (cycle-safe).
  const descendantsMemo = new Map<string, string[]>();
  const subtreeCountMemo = new Map<string, number>();

  const computeSubtree = (locId: string, path: Set<string>): string[] => {
    const cached = descendantsMemo.get(locId);
    if (cached) return cached;
    const acc = new Set<string>([locId]);
    const nextPath = new Set(path);
    nextPath.add(locId);
    for (const child of childrenMap.get(locId) || []) {
      if (nextPath.has(child.id)) continue;
      for (const descId of computeSubtree(child.id, nextPath)) {
        acc.add(descId);
      }
    }
    const ids = Array.from(acc);
    let totalRacks = 0;
    for (const id of ids) {
      totalRacks += directCountByLoc.get(id) || 0;
    }
    descendantsMemo.set(locId, ids);
    subtreeCountMemo.set(locId, totalRacks);
    return ids;
  };

  for (const loc of visibleLocs) {
    computeSubtree(loc.id, new Set());
  }

  const flattened: FlattenedLocationNode[] = [];
  const emitted = new Set<string>();
  const reachableFromRoot = new Set<string>();

  const markReachable = (locId: string) => {
    if (reachableFromRoot.has(locId)) return;
    reachableFromRoot.add(locId);
    for (const child of childrenMap.get(locId) || []) {
      markReachable(child.id);
    }
  };
  for (const root of roots) {
    markReachable(root.id);
  }

  const walk = (node: SpatialLocationNode, depth: number) => {
    if (emitted.has(node.id)) return;
    emitted.add(node.id);
    const children = sortSiblings(childrenMap.get(node.id) || []).filter(
      (c) => !emitted.has(c.id),
    );
    flattened.push({
      loc: node,
      depth,
      hasChildren: children.length > 0,
      directRackCount: directCountByLoc.get(node.id) || 0,
      subtreeRackCount: subtreeCountMemo.get(node.id) ?? (directCountByLoc.get(node.id) || 0),
      descendantIds: descendantsMemo.get(node.id) || [node.id],
    });
    if (!collapsedIds.has(node.id)) {
      for (const child of children) {
        walk(child, depth + 1);
      }
    }
  };

  for (const root of sortSiblings(roots)) {
    walk(root, 0);
  }
  // Safety pass only for disconnected cycles unreachable from any root
  for (const loc of sortSiblings(visibleLocs)) {
    if (!reachableFromRoot.has(loc.id) && !emitted.has(loc.id)) {
      walk(loc, 0);
    }
  }

  return flattened;
}

export function isRackAlerting(rack: RackSummary, layout?: RackLayout): boolean {
  if (
    (rack.offline_device_count ?? 0) > 0 ||
    rack.health_status === 'offline' ||
    rack.health_status === 'partial'
  ) {
    return true;
  }
  if (layout?.devices?.length) {
    return layout.devices.some((dev) =>
      ALERT_DEVICE_STATUSES.has((dev.status || '').toLowerCase()),
    );
  }
  return false;
}

export function isIndustrialRack(
  rack: RackSummary,
  loc?: SpatialLocationNode,
): boolean {
  if (rack.mount_form && INDUSTRIAL_MOUNT_FORMS.has(rack.mount_form)) {
    return true;
  }
  if (loc?.location_type && INDUSTRIAL_LOCATION_TYPES.has(loc.location_type)) {
    return true;
  }
  return false;
}
