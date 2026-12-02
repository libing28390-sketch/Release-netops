import {
  aggregateHealthStatus,
  type ResolvedSiteGeo,
  type SiteHealthStatus,
} from './siteGeoResolver';

export type MapScope = 'china' | 'world';
export type MapProjectionFn = (coord: [number, number]) => [number, number] | null;

export interface RectBox {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface MapClusterNode {
  id: string;
  /** Canonical city or region name */
  label: string;
  /** Concise single-line label (e.g. "北京 · 1站") with zero duplicate counts */
  shortLabel: string;
  /** Pre-transform projected X/Y */
  x: number;
  y: number;
  /** Screen-space X/Y (x * zoom + panX, y * zoom + panY) */
  sx: number;
  sy: number;
  /** Representative geographic coordinates */
  lon: number;
  lat: number;
  isMultiCity: boolean;
  hasCoincidentCoords: boolean;
  cityCount: number;
  siteCount: number;
  sites: ResolvedSiteGeo[];
  rackCount: number;
  deviceCount: number;
  usedU: number;
  totalU: number;
  uUtilizationPct: number | null;
  ratedPowerW: number | null;
  measuredPowerW: number | null;
  offlineCount: number;
  healthStatus: SiteHealthStatus;
  alerting: boolean;
  containsSelectedSite: boolean;
  containsHoveredSite: boolean;
}

export interface MapClusterTotals {
  siteCount: number;
  locatedSiteCount: number;
  unlocatedSiteCount: number;
  rackCount: number;
  deviceCount: number;
  usedU: number;
  totalU: number;
  offlineCount: number;
}

export interface MapClusterResult {
  clusters: MapClusterNode[];
  unlocatedSites: ResolvedSiteGeo[];
  totals: MapClusterTotals;
}

export interface BuildMapClustersParams {
  sites: readonly ResolvedSiteGeo[];
  mapScope: MapScope;
  zoom: number;
  panX: number;
  panY: number;
  projection: MapProjectionFn;
  selectedSiteId?: string | null;
  hoveredSiteId?: string | null;
  /** Screen-space clustering radius (px) for world mode at low zoom (default: 40) */
  worldClusterRadiusPx?: number;
  /** Zoom threshold above which world mode stops pixel-distance clustering (default: 2.6) */
  worldDeclusterZoom?: number;
  zh?: boolean;
}

export interface SpiderfyPoint {
  index: number;
  x: number;
  y: number;
  angleRad: number;
  armLength: number;
}

export type LabelDirection = 'R' | 'L' | 'T' | 'B' | 'TR' | 'TL' | 'BR' | 'BL';
export type LabelKind = 'site' | 'geo';

export interface LabelCandidateInput {
  id: string;
  text: string;
  anchorX: number;
  anchorY: number;
  markerRadius?: number;
  kind: LabelKind;
  healthStatus?: SiteHealthStatus;
  isSelected?: boolean;
  isHovered?: boolean;
  width?: number;
  height?: number;
  weight?: number;
  prominent?: boolean;
}

export interface PlacedLabel {
  id: string;
  text: string;
  kind: LabelKind;
  anchorX: number;
  anchorY: number;
  box: RectBox;
  /** Center X of label box */
  x: number;
  /** Center Y of label box */
  y: number;
  direction: LabelDirection;
  leaderLine: boolean;
  leaderFrom: { x: number; y: number } | null;
  leaderTo: { x: number; y: number } | null;
  priority: number;
}

export interface LayoutMapLabelsParams {
  candidates: readonly LabelCandidateInput[];
  viewportWidth: number;
  viewportHeight: number;
  obstacles?: readonly RectBox[];
  edgePadding?: number;
  labelGap?: number;
  diagonalOffset?: number;
  maxVisibleLabels?: number;
}

export interface LayoutMapLabelsResult {
  placed: PlacedLabel[];
  hiddenIds: string[];
}

export interface ViewportPadding {
  top?: number;
  right?: number;
  bottom?: number;
  left?: number;
}

export interface ComputeFitViewportParams {
  points: ReadonlyArray<{ lon: number; lat: number }>;
  projection: MapProjectionFn;
  width: number;
  height: number;
  mapScope: MapScope;
  padding?: ViewportPadding;
  obstacles?: readonly RectBox[];
  maxZoom?: number;
  singlePointMaxZoom?: number;
  minZoom?: number;
}

export interface AntimeridianSpanResult {
  minLon: number;
  maxLon: number;
  centerLon: number;
  spanDeg: number;
  crossesAntimeridian: boolean;
}

export interface FitViewportResult {
  zoom: number;
  panX: number;
  panY: number;
  crossesAntimeridian: boolean;
  centerLon: number | null;
  lonSpanDeg: number;
}

// ============================================================================
// Geometry & Spatial Grid Helpers
// ============================================================================

export function boxesOverlap(a: RectBox, b: RectBox): boolean {
  return !(a.x2 <= b.x1 || a.x1 >= b.x2 || a.y2 <= b.y1 || a.y1 >= b.y2);
}

interface TaggedBox {
  box: RectBox;
  ownerId: string | null;
}

class SpatialBoxGrid {
  private readonly cellSize: number;
  private readonly cells = new Map<string, TaggedBox[]>();

  constructor(cellSize = 64) {
    this.cellSize = Math.max(16, cellSize);
  }

  insert(box: RectBox, ownerId: string | null): void {
    const entry: TaggedBox = { box, ownerId };
    const cx1 = Math.floor(box.x1 / this.cellSize);
    const cy1 = Math.floor(box.y1 / this.cellSize);
    const cx2 = Math.floor(box.x2 / this.cellSize);
    const cy2 = Math.floor(box.y2 / this.cellSize);
    for (let cx = cx1; cx <= cx2; cx++) {
      for (let cy = cy1; cy <= cy2; cy++) {
        const key = `${cx},${cy}`;
        const bucket = this.cells.get(key);
        if (bucket) bucket.push(entry);
        else this.cells.set(key, [entry]);
      }
    }
  }

  collides(box: RectBox, ignoreOwnerId: string | null): boolean {
    const cx1 = Math.floor(box.x1 / this.cellSize);
    const cy1 = Math.floor(box.y1 / this.cellSize);
    const cx2 = Math.floor(box.x2 / this.cellSize);
    const cy2 = Math.floor(box.y2 / this.cellSize);
    for (let cx = cx1; cx <= cx2; cx++) {
      for (let cy = cy1; cy <= cy2; cy++) {
        const bucket = this.cells.get(`${cx},${cy}`);
        if (!bucket) continue;
        for (let i = 0; i < bucket.length; i++) {
          const item = bucket[i];
          if (ignoreOwnerId !== null && item.ownerId === ignoreOwnerId) continue;
          if (boxesOverlap(box, item.box)) return true;
        }
      }
    }
    return false;
  }
}

function cleanCityDisplayName(label: string): string {
  return label.replace(/(特别行政区|市)$/, '').trim() || label;
}

function detectCoincidentCoords(sites: readonly ResolvedSiteGeo[]): boolean {
  if (sites.length <= 1) return false;
  const seen = new Set<string>();
  for (const s of sites) {
    if (s.lon === null || s.lat === null) continue;
    const key = `${s.lon.toFixed(5)},${s.lat.toFixed(5)}`;
    if (seen.has(key)) return true;
    seen.add(key);
  }
  return false;
}

function sumNullable(values: Array<number | null>): number | null {
  let sum = 0;
  let hasAny = false;
  for (const v of values) {
    if (v !== null && Number.isFinite(v)) {
      sum += v;
      hasAny = true;
    }
  }
  return hasAny ? sum : null;
}

// ============================================================================
// MAP-001: Decoupled Clustering, Deduplication & Spiderfy
// ============================================================================

interface CityBucket {
  cityKey: string;
  cityLabel: string;
  sites: ResolvedSiteGeo[];
  lon: number;
  lat: number;
  x: number;
  y: number;
  sx: number;
  sy: number;
  rackCount: number;
}

export function buildMapClusters(params: BuildMapClustersParams): MapClusterResult {
  const {
    sites,
    mapScope,
    zoom,
    panX,
    panY,
    projection,
    selectedSiteId = null,
    hoveredSiteId = null,
    worldClusterRadiusPx = 40,
    worldDeclusterZoom = 2.6,
    zh = true,
  } = params;

  // 1. Deduplicate sites by unique ID
  const seenSiteIds = new Set<string>();
  const deduped: ResolvedSiteGeo[] = [];
  for (const s of sites) {
    const id = s.site.id;
    if (id && seenSiteIds.has(id)) continue;
    if (id) seenSiteIds.add(id);
    deduped.push(s);
  }

  const unlocatedSites: ResolvedSiteGeo[] = [];
  const cityBucketsMap = new Map<string, ResolvedSiteGeo[]>();

  let totalRacks = 0;
  let totalDevices = 0;
  let totalUsedU = 0;
  let totalTotalU = 0;
  let totalOffline = 0;

  for (const s of deduped) {
    totalRacks += s.rackCount;
    totalDevices += s.deviceCount;
    totalUsedU += s.usedU;
    totalTotalU += s.totalU;
    totalOffline += s.offlineCount;

    if (!s.hasValidCoord || s.lon === null || s.lat === null) {
      unlocatedSites.push(s);
      continue;
    }

    const cityKey =
      String(s.site.adcode || '').trim().toLowerCase() ||
      s.normalizedCityKey ||
      `${s.lon.toFixed(2)},${s.lat.toFixed(2)}`;
    const list = cityBucketsMap.get(cityKey);
    if (list) list.push(s);
    else cityBucketsMap.set(cityKey, [s]);
  }

  // 2. Build deterministic city-level buckets (never hardcoding any city names)
  const cityBuckets: CityBucket[] = [];
  for (const [cityKey, bucketSites] of cityBucketsMap.entries()) {
    bucketSites.sort(
      (a, b) =>
        b.rackCount - a.rackCount ||
        a.site.site_name.localeCompare(b.site.site_name, 'zh-CN') ||
        a.site.id.localeCompare(b.site.id),
    );
    const primary = bucketSites[0];
    const lon = primary.lon as number;
    const lat = primary.lat as number;
    const pt = projection([lon, lat]);
    if (!pt) {
      // If projection clips this point, keep totals honest by treating as unlocated in current projection
      unlocatedSites.push(...bucketSites);
      continue;
    }
    const [x, y] = pt;
    const sx = x * zoom + panX;
    const sy = y * zoom + panY;
    const rackCount = bucketSites.reduce((sum, item) => sum + item.rackCount, 0);
    cityBuckets.push({
      cityKey,
      cityLabel: primary.cityLabel,
      sites: bucketSites,
      lon,
      lat,
      x,
      y,
      sx,
      sy,
      rackCount,
    });
  }

  // Deterministic order before optional world spatial clustering
  cityBuckets.sort(
    (a, b) =>
      b.rackCount - a.rackCount ||
      b.sites.length - a.sites.length ||
      a.cityKey.localeCompare(b.cityKey),
  );

  // 3. Mode-specific grouping:
  // - 'china' mode: strictly group by normalized city/adcode only (never merge distinct cities)
  // - 'world' mode at low zoom: O(N) spatial hash screen-space clustering
  const groupedBuckets: CityBucket[][] = [];

  if (mapScope === 'world' && zoom < worldDeclusterZoom && worldClusterRadiusPx > 0) {
    const cellSize = Math.max(8, worldClusterRadiusPx);
    const radiusSq = worldClusterRadiusPx * worldClusterRadiusPx;
    const grid = new Map<string, number[]>();

    for (let i = 0; i < cityBuckets.length; i++) {
      const b = cityBuckets[i];
      const gx = Math.floor(b.sx / cellSize);
      const gy = Math.floor(b.sy / cellSize);
      const key = `${gx},${gy}`;
      const list = grid.get(key);
      if (list) list.push(i);
      else grid.set(key, [i]);
    }

    const visited = new Uint8Array(cityBuckets.length);
    for (let i = 0; i < cityBuckets.length; i++) {
      if (visited[i]) continue;
      visited[i] = 1;
      const seed = cityBuckets[i];
      const group: CityBucket[] = [seed];

      const gx = Math.floor(seed.sx / cellSize);
      const gy = Math.floor(seed.sy / cellSize);

      for (let dx = -1; dx <= 1; dx++) {
        for (let dy = -1; dy <= 1; dy++) {
          const neighbors = grid.get(`${gx + dx},${gy + dy}`);
          if (!neighbors) continue;
          for (let k = 0; k < neighbors.length; k++) {
            const j = neighbors[k];
            if (visited[j]) continue;
            const nb = cityBuckets[j];
            const distSq = (seed.sx - nb.sx) ** 2 + (seed.sy - nb.sy) ** 2;
            if (distSq <= radiusSq) {
              visited[j] = 1;
              group.push(nb);
            }
          }
        }
      }
      groupedBuckets.push(group);
    }
  } else {
    for (const bucket of cityBuckets) {
      groupedBuckets.push([bucket]);
    }
  }

  // 4. Materialize MapClusterNode[]
  const clusters: MapClusterNode[] = groupedBuckets.map((group) => {
    const allSites = group.flatMap((g) => g.sites);
    const cityCount = group.length;
    const isMultiCity = cityCount > 1;
    const primary = group[0];

    let sumX = 0;
    let sumY = 0;
    let totalWeight = 0;
    for (const g of group) {
      const w = Math.max(1, g.sites.length);
      sumX += g.x * w;
      sumY += g.y * w;
      totalWeight += w;
    }
    const x = sumX / totalWeight;
    const y = sumY / totalWeight;
    const sx = x * zoom + panX;
    const sy = y * zoom + panY;

    const rackCount = allSites.reduce((s, item) => s + item.rackCount, 0);
    const deviceCount = allSites.reduce((s, item) => s + item.deviceCount, 0);
    const usedU = allSites.reduce((s, item) => s + item.usedU, 0);
    const totalU = allSites.reduce((s, item) => s + item.totalU, 0);
    const offlineCount = allSites.reduce((s, item) => s + item.offlineCount, 0);
    const ratedPowerW = sumNullable(allSites.map((s) => s.ratedPowerW));
    const measuredPowerW = sumNullable(allSites.map((s) => s.measuredPowerW));
    const healthStatus = aggregateHealthStatus(allSites.map((s) => s.healthStatus));
    const alerting = healthStatus === 'critical' || healthStatus === 'warning';
    const containsSelectedSite = Boolean(
      selectedSiteId && allSites.some((s) => s.site.id === selectedSiteId),
    );
    const containsHoveredSite = Boolean(
      hoveredSiteId && allSites.some((s) => s.site.id === hoveredSiteId),
    );

    const primaryName = cleanCityDisplayName(primary.cityLabel);
    const label = isMultiCity
      ? zh
        ? `${primaryName}等${cityCount}城`
        : `${primaryName} +${cityCount - 1}`
      : primaryName;
    const shortLabel = zh
      ? `${label} · ${allSites.length}站`
      : `${label} · ${allSites.length}`;

    const id = isMultiCity
      ? `cluster-${group.map((g) => g.cityKey).sort().join('__')}`
      : `city-${primary.cityKey}`;

    return {
      id,
      label,
      shortLabel,
      x,
      y,
      sx,
      sy,
      lon: primary.lon,
      lat: primary.lat,
      isMultiCity,
      hasCoincidentCoords: detectCoincidentCoords(allSites),
      cityCount,
      siteCount: allSites.length,
      sites: allSites,
      rackCount,
      deviceCount,
      usedU,
      totalU,
      uUtilizationPct: totalU > 0 ? Math.min(100, Math.round((usedU / totalU) * 100)) : null,
      ratedPowerW,
      measuredPowerW,
      offlineCount,
      healthStatus,
      alerting,
      containsSelectedSite,
      containsHoveredSite,
    };
  });

  clusters.sort(
    (a, b) =>
      Number(b.containsSelectedSite) - Number(a.containsSelectedSite) ||
      b.rackCount - a.rackCount ||
      b.siteCount - a.siteCount ||
      a.id.localeCompare(b.id),
  );

  const locatedSiteCount = clusters.reduce((s, c) => s + c.siteCount, 0);

  return {
    clusters,
    unlocatedSites,
    totals: {
      siteCount: deduped.length,
      locatedSiteCount,
      unlocatedSiteCount: unlocatedSites.length,
      rackCount: totalRacks,
      deviceCount: totalDevices,
      usedU: totalUsedU,
      totalU: totalTotalU,
      offlineCount: totalOffline,
    },
  };
}

/**
 * MAP-001: Compute temporary screen-space spiderfy positions for exact coincident coordinates.
 * Never mutates original site coordinates.
 */
export function computeSpiderfyPositions(
  count: number,
  cx: number,
  cy: number,
  radius = 28,
): SpiderfyPoint[] {
  if (count <= 0 || !Number.isFinite(cx) || !Number.isFinite(cy)) return [];
  if (count === 1) {
    return [{ index: 0, x: cx, y: cy, angleRad: 0, armLength: 0 }];
  }

  const baseRadius = Math.max(12, radius);
  const points: SpiderfyPoint[] = [];

  if (count <= 8) {
    const step = (Math.PI * 2) / count;
    const startAngle = -Math.PI / 2;
    for (let i = 0; i < count; i++) {
      const angle = startAngle + i * step;
      points.push({
        index: i,
        x: cx + Math.cos(angle) * baseRadius,
        y: cy + Math.sin(angle) * baseRadius,
        angleRad: angle,
        armLength: baseRadius,
      });
    }
    return points;
  }

  // Archimedean spiral for > 8 coincident markers
  let angle = -Math.PI / 2;
  const legSeparation = Math.max(18, baseRadius * 0.72);
  for (let i = 0; i < count; i++) {
    const r = baseRadius + (legSeparation / (Math.PI * 2)) * (angle + Math.PI / 2);
    points.push({
      index: i,
      x: cx + Math.cos(angle) * r,
      y: cy + Math.sin(angle) * r,
      angleRad: angle,
      armLength: r,
    });
    angle += legSeparation / Math.max(baseRadius, r);
  }
  return points;
}

// ============================================================================
// MAP-002: 8-Direction Label Collision Engine
// ============================================================================

const DIRECTIONS_8: readonly LabelDirection[] = ['R', 'L', 'T', 'B', 'TR', 'TL', 'BR', 'BL'];

function computeLabelPriority(c: LabelCandidateInput): number {
  if (c.isSelected) return 600;
  if (c.isHovered) return 500;
  if (c.kind === 'site') {
    if (c.healthStatus === 'critical') return 400;
    if (c.healthStatus === 'warning') return 300;
    return 200;
  }
  return c.prominent ? 110 : 100;
}

function estimateTextWidth(text: string, kind: LabelKind): number {
  let width = 0;
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    width += code > 0x2e80 ? 11.2 : 6.6;
  }
  const pad = kind === 'site' ? 14 : 8;
  return Math.max(24, Math.ceil(width + pad));
}

function buildDirectionPlacement(
  anchorX: number,
  anchorY: number,
  markerRadius: number,
  width: number,
  height: number,
  direction: LabelDirection,
  gap: number,
  diagonalOffset: number,
): {
  box: RectBox;
  leaderLine: boolean;
  leaderFrom: { x: number; y: number } | null;
  leaderTo: { x: number; y: number } | null;
} {
  const d = markerRadius + gap;
  const diag = Math.round((markerRadius + gap + diagonalOffset) * 0.78);
  let x1 = 0;
  let y1 = 0;
  let leaderLine = false;
  let leaderFrom: { x: number; y: number } | null = null;
  let leaderTo: { x: number; y: number } | null = null;

  switch (direction) {
    case 'R':
      x1 = anchorX + d;
      y1 = anchorY - height / 2;
      break;
    case 'L':
      x1 = anchorX - d - width;
      y1 = anchorY - height / 2;
      break;
    case 'T':
      x1 = anchorX - width / 2;
      y1 = anchorY - d - height;
      break;
    case 'B':
      x1 = anchorX - width / 2;
      y1 = anchorY + d;
      break;
    case 'TR':
      x1 = anchorX + diag;
      y1 = anchorY - diag - height;
      leaderLine = true;
      leaderFrom = { x: anchorX + markerRadius * 0.7, y: anchorY - markerRadius * 0.7 };
      leaderTo = { x: x1, y: y1 + height };
      break;
    case 'TL':
      x1 = anchorX - diag - width;
      y1 = anchorY - diag - height;
      leaderLine = true;
      leaderFrom = { x: anchorX - markerRadius * 0.7, y: anchorY - markerRadius * 0.7 };
      leaderTo = { x: x1 + width, y: y1 + height };
      break;
    case 'BR':
      x1 = anchorX + diag;
      y1 = anchorY + diag;
      leaderLine = true;
      leaderFrom = { x: anchorX + markerRadius * 0.7, y: anchorY + markerRadius * 0.7 };
      leaderTo = { x: x1, y: y1 };
      break;
    case 'BL':
      x1 = anchorX - diag - width;
      y1 = anchorY + diag;
      leaderLine = true;
      leaderFrom = { x: anchorX - markerRadius * 0.7, y: anchorY + markerRadius * 0.7 };
      leaderTo = { x: x1 + width, y: y1 };
      break;
  }

  return {
    box: { x1, y1, x2: x1 + width, y2: y1 + height },
    leaderLine,
    leaderFrom,
    leaderTo,
  };
}

function isInsideViewport(box: RectBox, w: number, h: number, pad: number): boolean {
  return box.x1 >= pad && box.y1 >= pad && box.x2 <= w - pad && box.y2 <= h - pad;
}

export function layoutMapLabels(params: LayoutMapLabelsParams): LayoutMapLabelsResult {
  const {
    candidates,
    viewportWidth,
    viewportHeight,
    obstacles = [],
    edgePadding = 8,
    labelGap = 6,
    diagonalOffset = 10,
    maxVisibleLabels,
  } = params;

  if (viewportWidth <= 0 || viewportHeight <= 0 || candidates.length === 0) {
    return { placed: [], hiddenIds: candidates.map((c) => c.id) };
  }

  const grid = new SpatialBoxGrid(64);

  // 1. Insert obstacles (toolbar, South China Sea inset, floating card, etc.)
  for (let i = 0; i < obstacles.length; i++) {
    grid.insert(obstacles[i], null);
  }

  // 2. Insert site marker hit boxes so labels avoid colliding with other site markers
  for (let i = 0; i < candidates.length; i++) {
    const c = candidates[i];
    if (c.kind !== 'site') continue;
    const r = Math.max(4, c.markerRadius ?? 8);
    if (
      c.anchorX + r < 0 ||
      c.anchorX - r > viewportWidth ||
      c.anchorY + r < 0 ||
      c.anchorY - r > viewportHeight
    ) {
      continue;
    }
    grid.insert(
      {
        x1: c.anchorX - r,
        y1: c.anchorY - r,
        x2: c.anchorX + r,
        y2: c.anchorY + r,
      },
      c.id,
    );
  }

  // 3. Deterministic priority sort (selected > hovered > critical > warning > normal > geoLabel)
  const ranked = candidates
    .map((candidate) => ({
      candidate,
      priority: computeLabelPriority(candidate),
      weight: candidate.weight ?? 0,
    }))
    .sort(
      (a, b) =>
        b.priority - a.priority ||
        b.weight - a.weight ||
        a.candidate.id.localeCompare(b.candidate.id),
    );

  const placed: PlacedLabel[] = [];
  const hiddenIds: string[] = [];

  for (let i = 0; i < ranked.length; i++) {
    const { candidate, priority } = ranked[i];

    // Quick viewport reject for far off-screen anchors
    if (
      candidate.anchorX < -80 ||
      candidate.anchorX > viewportWidth + 80 ||
      candidate.anchorY < -80 ||
      candidate.anchorY > viewportHeight + 80
    ) {
      hiddenIds.push(candidate.id);
      continue;
    }

    if (
      maxVisibleLabels !== undefined &&
      placed.length >= maxVisibleLabels &&
      !candidate.isSelected &&
      !candidate.isHovered
    ) {
      hiddenIds.push(candidate.id);
      continue;
    }

    const width = candidate.width ?? estimateTextWidth(candidate.text, candidate.kind);
    const height = candidate.height ?? (candidate.kind === 'site' ? 22 : 15);
    const markerRadius = candidate.markerRadius ?? (candidate.kind === 'site' ? 8 : 0);

    if (candidate.kind === 'geo') {
      const box: RectBox = {
        x1: candidate.anchorX - width / 2,
        y1: candidate.anchorY - height / 2,
        x2: candidate.anchorX + width / 2,
        y2: candidate.anchorY + height / 2,
      };
      if (isInsideViewport(box, viewportWidth, viewportHeight, edgePadding) && !grid.collides(box, null)) {
        grid.insert(box, candidate.id);
        placed.push({
          id: candidate.id,
          text: candidate.text,
          kind: 'geo',
          anchorX: candidate.anchorX,
          anchorY: candidate.anchorY,
          box,
          x: candidate.anchorX,
          y: candidate.anchorY,
          direction: 'T',
          leaderLine: false,
          leaderFrom: null,
          leaderTo: null,
          priority,
        });
      } else {
        hiddenIds.push(candidate.id);
      }
      continue;
    }

    // Site labels: evaluate 8 candidate directions in deterministic order
    let chosen: PlacedLabel | null = null;
    for (let dIdx = 0; dIdx < DIRECTIONS_8.length; dIdx++) {
      const dir = DIRECTIONS_8[dIdx];
      const attempt = buildDirectionPlacement(
        candidate.anchorX,
        candidate.anchorY,
        markerRadius,
        width,
        height,
        dir,
        labelGap,
        diagonalOffset,
      );
      if (!isInsideViewport(attempt.box, viewportWidth, viewportHeight, edgePadding)) {
        continue;
      }
      if (grid.collides(attempt.box, candidate.id)) {
        continue;
      }
      chosen = {
        id: candidate.id,
        text: candidate.text,
        kind: 'site',
        anchorX: candidate.anchorX,
        anchorY: candidate.anchorY,
        box: attempt.box,
        x: (attempt.box.x1 + attempt.box.x2) / 2,
        y: (attempt.box.y1 + attempt.box.y2) / 2,
        direction: dir,
        leaderLine: attempt.leaderLine,
        leaderFrom: attempt.leaderFrom,
        leaderTo: attempt.leaderTo,
        priority,
      };
      break;
    }

    if (chosen) {
      grid.insert(chosen.box, candidate.id);
      placed.push(chosen);
    } else {
      hiddenIds.push(candidate.id);
    }
  }

  return { placed, hiddenIds };
}

// ============================================================================
// MAP-003: Responsive Viewport, Bounded Pan & Antimeridian Span
// ============================================================================

export function clampViewportPan(
  panX: number,
  panY: number,
  zoom: number,
  width: number,
  height: number,
): { panX: number; panY: number } {
  if (
    !Number.isFinite(zoom) ||
    !Number.isFinite(width) ||
    !Number.isFinite(height) ||
    width <= 0 ||
    height <= 0 ||
    zoom <= 0 ||
    Math.abs(zoom - 1) <= 0.001
  ) {
    return { panX: 0, panY: 0 };
  }
  const safePanX = Number.isFinite(panX) ? panX : 0;
  const safePanY = Number.isFinite(panY) ? panY : 0;
  if (zoom < 1) {
    // Allow zooming out (e.g. 0.5x..0.99x) while keeping the map bounded inside the viewport
    const maxOffsetX = width * (1 - zoom);
    const maxOffsetY = height * (1 - zoom);
    return {
      panX: Math.min(maxOffsetX, Math.max(0, safePanX)),
      panY: Math.min(maxOffsetY, Math.max(0, safePanY)),
    };
  }
  const minX = width * (1 - zoom);
  const minY = height * (1 - zoom);
  return {
    panX: Math.min(0, Math.max(minX, safePanX)),
    panY: Math.min(0, Math.max(minY, safePanY)),
  };
}

function normalizeLon(lon: number): number {
  let v = ((lon + 180) % 360 + 360) % 360 - 180;
  if (v === -180 && lon > 0) v = 180;
  return v;
}

/**
 * MAP-003 / T19: Compute minimal circular longitude span, detecting antimeridian (±180°) crossings.
 */
export function computeAntimeridianLonSpan(longitudes: readonly number[]): AntimeridianSpanResult {
  const valid = longitudes.filter((l) => Number.isFinite(l)).map(normalizeLon);
  if (valid.length === 0) {
    return { minLon: 0, maxLon: 0, centerLon: 0, spanDeg: 0, crossesAntimeridian: false };
  }
  if (valid.length === 1) {
    return {
      minLon: valid[0],
      maxLon: valid[0],
      centerLon: valid[0],
      spanDeg: 0,
      crossesAntimeridian: false,
    };
  }

  const sorted = [...valid].sort((a, b) => a - b);
  let maxGap = -1;
  let maxGapIndex = -1;

  for (let i = 0; i < sorted.length - 1; i++) {
    const gap = sorted[i + 1] - sorted[i];
    if (gap > maxGap) {
      maxGap = gap;
      maxGapIndex = i;
    }
  }

  // Wrap-around gap across ±180°
  const wrapGap = sorted[0] + 360 - sorted[sorted.length - 1];
  if (wrapGap >= maxGap) {
    const minLon = sorted[0];
    const maxLon = sorted[sorted.length - 1];
    return {
      minLon,
      maxLon,
      centerLon: (minLon + maxLon) / 2,
      spanDeg: maxLon - minLon,
      crossesAntimeridian: false,
    };
  }

  // Minimal covering arc crosses ±180°
  const startLon = sorted[maxGapIndex + 1];
  const endLon = sorted[maxGapIndex];
  const spanDeg = 360 - maxGap;
  const centerLon = normalizeLon(startLon + spanDeg / 2);
  return {
    minLon: startLon,
    maxLon: endLon,
    centerLon,
    spanDeg,
    crossesAntimeridian: true,
  };
}

export function computeFitViewport(params: ComputeFitViewportParams): FitViewportResult {
  const {
    points,
    projection,
    width,
    height,
    mapScope,
    padding = {},
    obstacles = [],
    maxZoom = 4.0,
    singlePointMaxZoom = 2.5,
    minZoom = 1.0,
  } = params;

  if (width <= 0 || height <= 0 || points.length === 0) {
    return {
      zoom: 1,
      panX: 0,
      panY: 0,
      crossesAntimeridian: false,
      centerLon: null,
      lonSpanDeg: 0,
    };
  }

  const lonSpan = computeAntimeridianLonSpan(points.map((p) => p.lon));
  const projected: Array<[number, number]> = [];
  for (const p of points) {
    const pt = projection([p.lon, p.lat]);
    if (pt && Number.isFinite(pt[0]) && Number.isFinite(pt[1])) {
      projected.push(pt);
    }
  }

  if (projected.length === 0) {
    return {
      zoom: 1,
      panX: 0,
      panY: 0,
      crossesAntimeridian: lonSpan.crossesAntimeridian,
      centerLon: lonSpan.centerLon,
      lonSpanDeg: lonSpan.spanDeg,
    };
  }

  let padLeft = padding.left ?? 48;
  let padRight = padding.right ?? 48;
  let padTop = padding.top ?? 48;
  let padBottom = padding.bottom ?? 40;

  // Reserve space for edge-docked obstacles (such as South China Sea inset on bottom-right)
  for (const ob of obstacles) {
    const obW = Math.max(0, ob.x2 - ob.x1);
    const obH = Math.max(0, ob.y2 - ob.y1);
    if (ob.x2 >= width - 24 && obW < width * 0.35) {
      padRight = Math.max(padRight, width - ob.x1 + 12);
    }
    if (ob.y1 <= 24 && obH < height * 0.25) {
      padTop = Math.max(padTop, ob.y2 + 12);
    }
  }

  const usableW = Math.max(width * 0.35, width - padLeft - padRight);
  const usableH = Math.max(height * 0.35, height - padTop - padBottom);
  const targetCenterX = padLeft + usableW / 2;
  const targetCenterY = padTop + usableH / 2;

  let minX = Infinity;
  let maxX = -Infinity;
  let minY = Infinity;
  let maxY = -Infinity;
  for (const [x, y] of projected) {
    if (x < minX) minX = x;
    if (x > maxX) maxX = x;
    if (y < minY) minY = y;
    if (y > maxY) maxY = y;
  }

  const spanX = maxX - minX;
  const spanY = maxY - minY;
  const cx = (minX + maxX) / 2;
  const cy = (minY + maxY) / 2;

  // Single point or all coincident points -> cap zoom at singlePointMaxZoom
  if (projected.length === 1 || (spanX < 1 && spanY < 1)) {
    const zoom = Math.min(maxZoom, Math.max(minZoom, singlePointMaxZoom));
    const clamped = clampViewportPan(
      targetCenterX - cx * zoom,
      targetCenterY - cy * zoom,
      zoom,
      width,
      height,
    );
    return {
      zoom,
      panX: clamped.panX,
      panY: clamped.panY,
      crossesAntimeridian: false,
      centerLon: lonSpan.centerLon,
      lonSpanDeg: lonSpan.spanDeg,
    };
  }

  // World mode antimeridian guard: if points wrap ±180° and projection splits them across opposite edges,
  // avoid over-zooming into empty ocean; keep full view cleanly framed.
  if (mapScope === 'world' && lonSpan.crossesAntimeridian && spanX > width * 0.72) {
    return {
      zoom: minZoom,
      panX: 0,
      panY: 0,
      crossesAntimeridian: true,
      centerLon: lonSpan.centerLon,
      lonSpanDeg: lonSpan.spanDeg,
    };
  }

  const rawZoom = Math.min(usableW / Math.max(40, spanX), usableH / Math.max(40, spanY));
  const zoom = Math.min(maxZoom, Math.max(minZoom, Number(rawZoom.toFixed(3))));
  const clamped = clampViewportPan(
    targetCenterX - cx * zoom,
    targetCenterY - cy * zoom,
    zoom,
    width,
    height,
  );

  return {
    zoom,
    panX: clamped.panX,
    panY: clamped.panY,
    crossesAntimeridian: lonSpan.crossesAntimeridian,
    centerLon: lonSpan.centerLon,
    lonSpanDeg: lonSpan.spanDeg,
  };
}
