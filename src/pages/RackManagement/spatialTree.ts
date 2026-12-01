import type { RackLayout, RackSummary, RackType } from './types';

export interface SpatialLocationNode {
  id: string;
  site_id: string;
  parent_id?: string | null;
  location_type: string;
  code: string;
  name: string;
  revision?: number;
  rack_count?: number;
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

export interface SiteTreeInput {
  id: string;
  site_code: string;
  site_name: string;
}

export interface UnifiedTreeRow {
  key: string;
  kind: 'site' | 'unassigned' | 'location' | 'rack';
  depth: number;
  siteId: string;
  hasChildren: boolean;
  rackCount: number;
  site?: SiteTreeInput;
  loc?: SpatialLocationNode;
  rack?: RackSummary;
}

export function computeMaxContiguousFreeU(
  totalU: number,
  layout?: RackLayout,
): number | null {
  if (!layout) return null;
  const safeTotalU = Math.max(1, totalU || layout.total_u || 42);
  const occupied = new Array<boolean>(safeTotalU + 1).fill(false);
  for (const dev of layout.devices || []) {
    if ((dev.mount_kind || 'u_mount') !== 'u_mount' || dev.start_u == null) continue;
    const startU = Math.max(1, Math.min(safeTotalU, dev.start_u));
    const h = Math.max(1, dev.height_u ?? dev.u_height ?? 1);
    const endU = Math.min(safeTotalU, startU + h - 1);
    for (let u = startU; u <= endU; u += 1) {
      occupied[u] = true;
    }
  }
  let maxRun = 0;
  let currentRun = 0;
  for (let u = 1; u <= safeTotalU; u += 1) {
    if (!occupied[u]) {
      currentRun += 1;
      if (currentRun > maxRun) maxRun = currentRun;
    } else {
      currentRun = 0;
    }
  }
  return maxRun;
}

interface InternalTreeNode {
  row: Omit<UnifiedTreeRow, 'depth'>;
  children: InternalTreeNode[];
  matchesSelf: boolean;
  matchesSubtree: boolean;
}

export function buildUnifiedInfraTree(
  sites: SiteTreeInput[],
  locations: SpatialLocationNode[],
  racks: RackSummary[],
  collapsedKeys: Set<string>,
  query = '',
): UnifiedTreeRow[] {
  const qLower = query.trim().toLowerCase();
  const siteMap = new Map<string, SiteTreeInput>();
  for (const site of sites) {
    if (site.id) siteMap.set(site.id, site);
  }
  for (const loc of locations) {
    const sid = loc.site_id || 'default';
    if (!siteMap.has(sid)) {
      siteMap.set(sid, { id: sid, site_code: sid, site_name: sid });
    }
  }
  for (const rack of racks) {
    const sid = rack.site_id || rack.datacenter || 'default';
    if (!siteMap.has(sid)) {
      siteMap.set(sid, {
        id: sid,
        site_code: rack.site_code || rack.datacenter || sid,
        site_name: rack.site_name || rack.site_label || rack.datacenter || sid,
      });
    }
  }

  const orderedSites = Array.from(siteMap.values()).sort((a, b) =>
    (a.site_name || a.site_code).localeCompare(b.site_name || b.site_code),
  );

  const locsBySite = new Map<string, SpatialLocationNode[]>();
  for (const loc of locations) {
    const sid = loc.site_id || 'default';
    const arr = locsBySite.get(sid) || [];
    arr.push(loc);
    locsBySite.set(sid, arr);
  }

  const racksBySite = new Map<string, RackSummary[]>();
  for (const rack of racks) {
    const sid = rack.site_id || rack.datacenter || 'default';
    const arr = racksBySite.get(sid) || [];
    arr.push(rack);
    racksBySite.set(sid, arr);
  }

  const makeRackNode = (rack: RackSummary, siteId: string): InternalTreeNode => {
    const matchesSelf =
      !qLower ||
      rack.name.toLowerCase().includes(qLower) ||
      (rack.room_name || rack.room || '').toLowerCase().includes(qLower);
    return {
      row: {
        key: `rack:${rack.id}`,
        kind: 'rack',
        siteId,
        hasChildren: false,
        rackCount: 1,
        rack,
      },
      children: [],
      matchesSelf,
      matchesSubtree: matchesSelf,
    };
  };

  const out: UnifiedTreeRow[] = [];

  for (const site of orderedSites) {
    const siteLocs = locsBySite.get(site.id) || [];
    const siteRacks = racksBySite.get(site.id) || [];
    const siteLocIds = new Set(siteLocs.map((l) => l.id));

    const racksByLocId = new Map<string, RackSummary[]>();
    const unassignedRacks: RackSummary[] = [];
    for (const rack of siteRacks) {
      if (rack.location_id && siteLocIds.has(rack.location_id)) {
        const list = racksByLocId.get(rack.location_id) || [];
        list.push(rack);
        racksByLocId.set(rack.location_id, list);
      } else {
        unassignedRacks.push(rack);
      }
    }

    const childrenByParent = new Map<string, SpatialLocationNode[]>();
    const rootLocs: SpatialLocationNode[] = [];
    for (const loc of siteLocs) {
      if (loc.parent_id && siteLocIds.has(loc.parent_id) && loc.parent_id !== loc.id) {
        const list = childrenByParent.get(loc.parent_id) || [];
        list.push(loc);
        childrenByParent.set(loc.parent_id, list);
      } else {
        rootLocs.push(loc);
      }
    }

    const builtLocIds = new Set<string>();
    const buildLocNode = (loc: SpatialLocationNode, path: Set<string>): InternalTreeNode => {
      builtLocIds.add(loc.id);
      const nextPath = new Set(path);
      nextPath.add(loc.id);

      const directRacks = (racksByLocId.get(loc.id) || [])
        .slice()
        .sort((a, b) => a.name.localeCompare(b.name))
        .map((r) => makeRackNode(r, site.id));

      const childLocs = (childrenByParent.get(loc.id) || [])
        .filter((c) => !nextPath.has(c.id))
        .slice()
        .sort((a, b) => a.name.localeCompare(b.name))
        .map((c) => buildLocNode(c, nextPath));

      const children = [...directRacks, ...childLocs];
      const directCount = Math.max(directRacks.length, typeof loc.rack_count === 'number' ? loc.rack_count : 0);
      const childLocRackCount = childLocs.reduce((sum, c) => sum + c.row.rackCount, 0);
      const rackCount = directCount + childLocRackCount;
      const typeZh = locationTypeLabel(loc.location_type, true).toLowerCase();
      const matchesSelf =
        !qLower ||
        loc.name.toLowerCase().includes(qLower) ||
        typeZh.includes(qLower);
      const matchesSubtree = matchesSelf || children.some((c) => c.matchesSubtree);

      return {
        row: {
          key: `loc:${loc.id}`,
          kind: 'location',
          siteId: site.id,
          hasChildren: children.length > 0,
          rackCount,
          loc,
        },
        children,
        matchesSelf,
        matchesSubtree,
      };
    };

    const siteChildren: InternalTreeNode[] = [];
    if (unassignedRacks.length > 0) {
      const rackChildren = unassignedRacks
        .slice()
        .sort((a, b) => a.name.localeCompare(b.name))
        .map((r) => makeRackNode(r, site.id));
      const matchesSelf =
        !qLower ||
        '未归属机柜'.includes(qLower) ||
        'unassigned'.includes(qLower);
      siteChildren.push({
        row: {
          key: `unassigned:${site.id}`,
          kind: 'unassigned',
          siteId: site.id,
          hasChildren: rackChildren.length > 0,
          rackCount: rackChildren.length,
        },
        children: rackChildren,
        matchesSelf,
        matchesSubtree: matchesSelf || rackChildren.some((c) => c.matchesSubtree),
      });
    }

    for (const rootLoc of rootLocs.slice().sort((a, b) => a.name.localeCompare(b.name))) {
      siteChildren.push(buildLocNode(rootLoc, new Set()));
    }
    for (const loc of siteLocs.slice().sort((a, b) => a.name.localeCompare(b.name))) {
      if (!builtLocIds.has(loc.id)) {
        siteChildren.push(buildLocNode(loc, new Set()));
      }
    }

    const totalSiteRacks = siteChildren.reduce((sum, c) => sum + c.row.rackCount, 0);
    const siteMatchesSelf =
      !qLower ||
      site.site_code.toLowerCase().includes(qLower) ||
      site.site_name.toLowerCase().includes(qLower);
    const siteNode: InternalTreeNode = {
      row: {
        key: `site:${site.id}`,
        kind: 'site',
        siteId: site.id,
        hasChildren: siteChildren.length > 0,
        rackCount: totalSiteRacks,
        site,
      },
      children: siteChildren,
      matchesSelf: siteMatchesSelf,
      matchesSubtree: siteMatchesSelf || siteChildren.some((c) => c.matchesSubtree),
    };

    const emit = (node: InternalTreeNode, depth: number, ancestorMatched: boolean) => {
      if (qLower && !node.matchesSubtree && !ancestorMatched) return;
      out.push({ ...node.row, depth });
      const forceExpand = Boolean(qLower);
      if (node.children.length > 0 && (forceExpand || !collapsedKeys.has(node.row.key))) {
        const nextAncestorMatched = ancestorMatched || (Boolean(qLower) && node.matchesSelf);
        for (const child of node.children) {
          emit(child, depth + 1, nextAncestorMatched);
        }
      }
    };

    emit(siteNode, 0, false);
  }

  return out;
}

/**
 * Item 07: Resolve initial site_id & location_id for the New Rack modal strictly from
 * explicit caller presets or the currently selected tree scope — NEVER from a stale spatial plan.
 */
export function resolveNewRackScope(params: {
  presetLocationId?: string;
  presetSiteId?: string;
  selectedSiteId: string;
  selectedLocationId: string;
  unassignedOnlySiteId: string;
  locations: SpatialLocationNode[];
  fallbackSiteId: string;
}): { siteId: string; locationId: string; locationName: string } {
  const locById = new Map(params.locations.map((l) => [l.id, l]));
  const explicitLoc =
    typeof params.presetLocationId === 'string' && params.presetLocationId
      ? locById.get(params.presetLocationId)
      : undefined;

  const siteId =
    (typeof params.presetSiteId === 'string' && params.presetSiteId) ||
    explicitLoc?.site_id ||
    params.selectedSiteId ||
    params.fallbackSiteId ||
    '';

  let candidateLocId = '';
  if (typeof params.presetLocationId === 'string' && params.presetLocationId) {
    candidateLocId = params.presetLocationId;
  } else if (!params.unassignedOnlySiteId && params.selectedLocationId) {
    candidateLocId = params.selectedLocationId;
  }

  const matchedLoc = candidateLocId ? locById.get(candidateLocId) : undefined;
  const locationId = matchedLoc && (!siteId || matchedLoc.site_id === siteId) ? matchedLoc.id : '';
  return {
    siteId,
    locationId,
    locationName: locationId && matchedLoc ? matchedLoc.name : '',
  };
}

/**
 * Item 06: Validate every non-empty rack_type_name in imported Excel rows against the loaded rackTypes dictionary.
 */
export function validateImportRackTypes(
  rows: Array<{ excelRow: number; rackTypeName?: string }>,
  rackTypes: RackType[],
  zh = true,
): { valid: boolean; errors: string[]; matchedByExcelRow: Map<number, RackType> } {
  const byLowerName = new Map<string, RackType>();
  for (const rt of rackTypes) {
    const key = (rt.name || '').trim().toLowerCase();
    if (key) byLowerName.set(key, rt);
  }
  const errors: string[] = [];
  const matchedByExcelRow = new Map<number, RackType>();
  for (const row of rows) {
    const rawName = (row.rackTypeName || '').trim();
    if (!rawName) continue;
    const found = byLowerName.get(rawName.toLowerCase());
    if (!found) {
      errors.push(
        zh
          ? `第 ${row.excelRow} 行：未知机柜类型「${rawName}」`
          : `Row ${row.excelRow}: unknown rack type "${rawName}"`,
      );
    } else {
      matchedByExcelRow.set(row.excelRow, found);
    }
  }
  return { valid: errors.length === 0, errors, matchedByExcelRow };
}
