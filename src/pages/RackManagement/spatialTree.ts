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

export interface LocationHierarchyRule {
  /** Allowed parent location_type values. Empty means site root only. */
  allowedParentTypes: string[];
  /** Whether a parent location is mandatory when creating this type. */
  requireParent: boolean;
  /** Canonical 2D plan kind coupled to this location type. */
  planKind: 'campus' | 'floor' | 'room';
  /** Localized label for the parent selector. */
  parentLabelZh: string;
  parentLabelEn: string;
  /** Localized guidance when no eligible parent exists yet in the site. */
  missingParentHintZh: string;
  missingParentHintEn: string;
}

const DEFAULT_ROOM_RULE: LocationHierarchyRule = {
  allowedParentTypes: ['floor'],
  requireParent: true,
  planKind: 'room',
  parentLabelZh: '所属楼层',
  parentLabelEn: 'Parent Floor',
  missingParentHintZh: '当前站点尚未创建楼层，请先在楼栋下创建楼层后再新增机房。',
  missingParentHintEn: 'No floors exist in this site yet. Create a floor under a building first.',
};

const WORKSHOP_SPACE_RULE: LocationHierarchyRule = {
  allowedParentTypes: ['building', 'floor', 'workshop'],
  requireParent: true,
  planKind: 'room',
  parentLabelZh: '所属楼栋 / 楼层',
  parentLabelEn: 'Parent Building / Floor',
  missingParentHintZh: '当前站点尚未创建楼栋或楼层，请先创建上级楼栋/楼层。',
  missingParentHintEn: 'Create a building or floor in this site first.',
};

export function getLocationHierarchyRule(locationType: string): LocationHierarchyRule {
  switch (locationType) {
    case 'campus':
    case 'building':
      return {
        allowedParentTypes: [],
        requireParent: false,
        planKind: 'campus',
        parentLabelZh: '所属站点',
        parentLabelEn: 'Site Root',
        missingParentHintZh: '',
        missingParentHintEn: '',
      };
    case 'outdoor':
    case 'outdoor_cabinet_site':
    case 'manhole':
      return {
        allowedParentTypes: ['campus', 'building'],
        requireParent: false,
        planKind: 'campus',
        parentLabelZh: '所属楼栋（可选）',
        parentLabelEn: 'Parent Building (optional)',
        missingParentHintZh: '',
        missingParentHintEn: '',
      };
    case 'floor':
      return {
        allowedParentTypes: ['building'],
        requireParent: true,
        planKind: 'floor',
        parentLabelZh: '所属楼栋',
        parentLabelEn: 'Parent Building',
        missingParentHintZh: '当前站点尚未创建楼栋，请先创建楼栋后再新增楼层。',
        missingParentHintEn: 'No buildings exist in this site yet. Create a building first.',
      };
    case 'workshop':
    case 'workshop_zone':
    case 'zone':
    case 'column':
    case 'pillar_station':
      return WORKSHOP_SPACE_RULE;
    case 'server_room':
    case 'telecom_closet':
    case 'shaft':
    default:
      return DEFAULT_ROOM_RULE;
  }
}

/**
 * Filter candidate parent locations strictly by site, disallowed IDs (self/descendants),
 * and the hierarchy rule for `locationType`. Nodes already attached to a parent (e.g.
 * floors inside a building) are sorted ahead of legacy unattached nodes.
 */
export function getEligibleParentLocations<T extends SpatialLocationNode>(
  locations: T[],
  siteId: string,
  locationType: string,
  disallowedIds?: Set<string>,
): T[] {
  const rule = getLocationHierarchyRule(locationType);
  if (rule.allowedParentTypes.length === 0) return [];
  const allowed = new Set(rule.allowedParentTypes);
  const eligible = locations.filter(
    (loc) =>
      (!siteId || loc.site_id === siteId) &&
      (!disallowedIds || !disallowedIds.has(loc.id)) &&
      allowed.has(loc.location_type),
  );
  return eligible.sort((a, b) => {
    const aHasParent = a.parent_id ? 0 : 1;
    const bHasParent = b.parent_id ? 0 : 1;
    if (aHasParent !== bHasParent) return aHasParent - bHasParent;
    return a.name.localeCompare(b.name);
  });
}

export function validateLocationHierarchy(params: {
  locationType: string;
  parentId?: string | null;
  siteId: string;
  locations: SpatialLocationNode[];
  isEditing?: boolean;
  disallowedIds?: Set<string>;
  zh?: boolean;
}): { valid: boolean; error: string } {
  const { locationType, parentId, siteId, locations, isEditing = false, disallowedIds, zh = true } = params;
  const rule = getLocationHierarchyRule(locationType);
  const cleanParentId = (parentId || '').trim();
  const eligible = getEligibleParentLocations(locations, siteId, locationType, disallowedIds);

  if (rule.allowedParentTypes.length === 0) {
    if (cleanParentId) {
      return {
        valid: false,
        error: zh
          ? '楼栋直接归属站点，不允许挂接在其他空间节点下。'
          : 'Buildings sit directly under a site and cannot have a parent location.',
      };
    }
    return { valid: true, error: '' };
  }

  if (cleanParentId) {
    const parent = locations.find((l) => l.id === cleanParentId);
    if (!parent || (siteId && parent.site_id !== siteId)) {
      return {
        valid: false,
        error: zh ? '所选上级空间不存在或不属于当前站点。' : 'Selected parent does not belong to this site.',
      };
    }
    if (disallowedIds?.has(parent.id)) {
      return {
        valid: false,
        error: zh ? '不能将节点挂接到自身或其子节点下。' : 'Cannot assign a node under itself or its descendants.',
      };
    }
    if (!rule.allowedParentTypes.includes(parent.location_type)) {
      return {
        valid: false,
        error: zh
          ? `层级不匹配：「${locationTypeLabel(locationType, true)}」只能挂接在「${rule.parentLabelZh}」下。`
          : `Invalid hierarchy: ${locationTypeLabel(locationType, false)} requires ${rule.parentLabelEn}.`,
      };
    }
    return { valid: true, error: '' };
  }

  if (rule.requireParent) {
    // Allow renaming legacy root nodes in a site that has zero eligible parents yet.
    if (isEditing && eligible.length === 0) {
      return { valid: true, error: '' };
    }
    if (eligible.length === 0) {
      return {
        valid: false,
        error: zh ? rule.missingParentHintZh : rule.missingParentHintEn,
      };
    }
    return {
      valid: false,
      error: zh ? `请选择${rule.parentLabelZh}（层级约束：站点 → 楼栋 → 楼层 → 机房）。` : `Please select ${rule.parentLabelEn}.`,
    };
  }

  return { valid: true, error: '' };
}

export interface ImportRackLocationResult {
  valid: boolean;
  error?: string;
  locationId?: string;
  roomName?: string;
  floorName?: string;
  siteId?: string;
}

/**
 * Resolve imported rack Excel row (Site -> Building -> Floor -> Room/Space)
 * into a canonical spatial location_id with strict hierarchy matching.
 */
export function resolveImportRackLocation(params: {
  excelRow: number;
  siteId?: string;
  buildingName?: string;
  floorName?: string;
  roomName?: string;
  locations: SpatialLocationNode[];
  zh?: boolean;
}): ImportRackLocationResult {
  const { excelRow, siteId = '', locations, zh = true } = params;
  const buildingRaw = (params.buildingName || '').trim();
  const floorRaw = (params.floorName || '').trim();
  const roomRaw = (params.roomName || '').trim();

  if (!buildingRaw && !floorRaw && !roomRaw) {
    return { valid: true };
  }

  const byId = new Map(locations.map((l) => [l.id, l]));
  const siteLocs = siteId ? locations.filter((l) => l.site_id === siteId) : locations;

  const matchesNode = (loc: SpatialLocationNode, needle: string) => {
    const n = needle.toLowerCase();
    return (
      loc.id.toLowerCase() === n ||
      (loc.code || '').trim().toLowerCase() === n ||
      loc.name.trim().toLowerCase() === n
    );
  };

  const fullPathOf = (loc: SpatialLocationNode): string => {
    const parts = [loc.name.trim()];
    const visited = new Set<string>([loc.id]);
    let pid = loc.parent_id;
    while (pid && !visited.has(pid)) {
      visited.add(pid);
      const p = byId.get(pid);
      if (!p) break;
      parts.unshift(p.name.trim());
      pid = p.parent_id;
    }
    return parts.join('/').toLowerCase();
  };

  // 1. Resolve Building if provided
  let matchedBuilding: SpatialLocationNode | undefined;
  if (buildingRaw) {
    matchedBuilding = siteLocs.find(
      (l) => (l.location_type === 'building' || l.location_type === 'campus') && matchesNode(l, buildingRaw),
    );
    if (!matchedBuilding) {
      return {
        valid: false,
        error: zh
          ? `第 ${excelRow} 行：未找到所属楼栋「${buildingRaw}」`
          : `Row ${excelRow}: building "${buildingRaw}" not found`,
      };
    }
  }

  // 2. Resolve Floor if provided
  let matchedFloor: SpatialLocationNode | undefined;
  if (floorRaw) {
    const floorCandidates = siteLocs.filter(
      (l) =>
        l.location_type === 'floor' &&
        (!matchedBuilding || l.parent_id === matchedBuilding.id),
    );
    matchedFloor = floorCandidates.find((l) => matchesNode(l, floorRaw));
    if (!matchedFloor && matchedBuilding) {
      return {
        valid: false,
        error: zh
          ? `第 ${excelRow} 行：楼栋「${matchedBuilding.name}」下未找到楼层「${floorRaw}」`
          : `Row ${excelRow}: floor "${floorRaw}" not found under building "${matchedBuilding.name}"`,
      };
    }
  }

  // 3. Resolve Room / Space if provided
  if (roomRaw) {
    const normalizedPathNeedle = roomRaw
      .split('/')
      .map((s) => s.trim())
      .filter(Boolean)
      .join('/')
      .toLowerCase();

    const buildingDescendants = matchedBuilding
      ? getDescendantIds(siteLocs, matchedBuilding.id)
      : undefined;

    const roomCandidates = siteLocs.filter((l) => {
      if (l.location_type === 'building' || l.location_type === 'campus' || l.location_type === 'floor') {
        return false;
      }
      if (matchedFloor) return l.parent_id === matchedFloor.id;
      if (buildingDescendants) return buildingDescendants.has(l.id);
      return true;
    });

    const matchedRoom = roomCandidates.find(
      (l) => matchesNode(l, roomRaw) || fullPathOf(l) === normalizedPathNeedle,
    );

    if (matchedRoom) {
      const parentFloor =
        matchedFloor ||
        (matchedRoom.parent_id && byId.get(matchedRoom.parent_id)?.location_type === 'floor'
          ? byId.get(matchedRoom.parent_id)
          : undefined);
      return {
        valid: true,
        locationId: matchedRoom.id,
        roomName: matchedRoom.name,
        floorName: parentFloor?.name || floorRaw || undefined,
        siteId: matchedRoom.site_id,
      };
    }

    // Check if user accidentally put a building or floor name in the room column
    const wrongLevel = siteLocs.find(
      (l) => (l.location_type === 'building' || l.location_type === 'floor') && matchesNode(l, roomRaw),
    );
    if (wrongLevel) {
      return {
        valid: false,
        error: zh
          ? `第 ${excelRow} 行：「${roomRaw}」是${locationTypeLabel(wrongLevel.location_type, true)}，机柜所属机房/空间不能直接填写楼栋或楼层`
          : `Row ${excelRow}: "${roomRaw}" is a ${locationTypeLabel(wrongLevel.location_type, false)}, not a room/space`,
      };
    }

    if (matchedBuilding || matchedFloor) {
      const scopeName = matchedFloor
        ? `${matchedBuilding ? `${matchedBuilding.name} / ` : ''}${matchedFloor.name}`
        : matchedBuilding!.name;
      return {
        valid: false,
        error: zh
          ? `第 ${excelRow} 行：「${scopeName}」下未找到机房/空间「${roomRaw}」`
          : `Row ${excelRow}: room/space "${roomRaw}" not found under "${scopeName}"`,
      };
    }

    // Legacy fallback: allow plain room text when no building/floor hierarchy was specified and no spatial node matched
    return {
      valid: true,
      roomName: roomRaw,
      floorName: floorRaw || undefined,
    };
  }

  // Building/Floor specified without Room -> reject if building was explicitly specified without room?
  // Allow rack to remain unassigned to room (only floor text kept) unless user explicitly filled building without room:
  if (matchedBuilding && !roomRaw) {
    return {
      valid: false,
      error: zh
        ? `第 ${excelRow} 行：已填写所属楼栋「${matchedBuilding.name}」，请同时填写「所属机房/空间」以归属机柜`
        : `Row ${excelRow}: building "${matchedBuilding.name}" specified; please also specify Room/Space`,
    };
  }

  return {
    valid: true,
    floorName: matchedFloor?.name || floorRaw || undefined,
  };
}

export interface TreeDragSource {
  kind: 'location' | 'rack';
  id: string;
  siteId: string;
  locationType?: string;
  parentId?: string | null;
  locationId?: string | null;
  name: string;
}

export interface TreeDropTarget {
  kind: 'site' | 'location';
  siteId: string;
  locationId?: string;
  locationType?: string;
  name: string;
}

export interface TreeDropEvaluation {
  allowed: boolean;
  isCrossSite: boolean;
  targetSiteId: string;
  targetParentId: string | null;
  reason?: string;
}

/**
 * Evaluate whether dragging `source` (a rack or a spatial location) onto `target`
 * (a site or a spatial location) satisfies the strict physical hierarchy:
 * Site -> Building -> Floor -> Room/Space -> Rack.
 */
export function evaluateTreeDropTarget(
  source: TreeDragSource,
  target: TreeDropTarget,
  locations: SpatialLocationNode[],
): TreeDropEvaluation {
  const deny = (reason?: string): TreeDropEvaluation => ({
    allowed: false,
    isCrossSite: source.siteId !== target.siteId,
    targetSiteId: target.siteId,
    targetParentId: target.kind === 'location' ? (target.locationId || null) : null,
    reason,
  });

  if (source.kind === 'rack') {
    if (target.kind !== 'location' || !target.locationId) {
      return deny('机柜只能搬迁到具体机房/空间下');
    }
    if (
      target.locationType === 'building' ||
      target.locationType === 'campus' ||
      target.locationType === 'floor'
    ) {
      return deny('机柜不能直接放入楼栋或楼层，请拖入具体机房/空间');
    }
    if (source.locationId === target.locationId) {
      return deny('机柜已在该机房中');
    }
    return {
      allowed: true,
      isCrossSite: source.siteId !== target.siteId,
      targetSiteId: target.siteId,
      targetParentId: target.locationId,
    };
  }

  // source.kind === 'location'
  const locType = source.locationType || 'server_room';
  const rule = getLocationHierarchyRule(locType);

  if (target.kind === 'site') {
    if (rule.allowedParentTypes.length > 0 && rule.requireParent) {
      return deny(`「${locationTypeLabel(locType, true)}」必须挂接在「${rule.parentLabelZh}」下`);
    }
    if (source.siteId === target.siteId && !source.parentId) {
      return deny('该节点已在此站点下');
    }
    return {
      allowed: true,
      isCrossSite: source.siteId !== target.siteId,
      targetSiteId: target.siteId,
      targetParentId: null,
    };
  }

  // target.kind === 'location'
  const targetLocId = target.locationId || '';
  if (!targetLocId || targetLocId === source.id) {
    return deny('不能拖放到自身');
  }
  if (source.parentId === targetLocId && source.siteId === target.siteId) {
    return deny('该节点已在此上级下');
  }
  const descendants = getDescendantIds(locations, source.id);
  if (descendants.has(targetLocId)) {
    return deny('不能拖放到自身的下级节点');
  }
  if (rule.allowedParentTypes.length === 0) {
    return deny('楼栋只能直接拖放到目标数据中心站点上');
  }
  if (!target.locationType || !rule.allowedParentTypes.includes(target.locationType)) {
    return deny(`「${locationTypeLabel(locType, true)}」只能拖放到「${rule.parentLabelZh}」下`);
  }
  return {
    allowed: true,
    isCrossSite: source.siteId !== target.siteId,
    targetSiteId: target.siteId,
    targetParentId: targetLocId,
  };
}
