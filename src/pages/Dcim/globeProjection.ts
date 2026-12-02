/**
 * Nexora DCIM 3D Globe Pure Math, Coordinate Reference, Occlusion, Clustering & Label Engine.
 *
 * Coordinate Reference System (CRS):
 * - Explicit WGS84 (`EPSG:4326`), units in decimal degrees:
 *   - Longitude `lon`: east-positive in `[-180, 180]`
 *   - Latitude  `lat`: north-positive in `[-90, 90]`
 * - Three.js right-handed sphere coordinates `(x, y, z)` (aligned 1:1 with `THREE.SphereGeometry` UV):
 *   - `x =  R * cos(lat) * cos(lon)`
 *   - `y =  R * sin(lat)`
 *   - `z = -R * cos(lat) * sin(lon)`
 *   - Equator / Prime Meridian `(0°, 0°)` -> `(+R, 0, 0)`, UV `(0.5, 0.5)`
 *   - East (`+90°E, 0°`) -> `(0, 0, -R)` (right when viewed from `(+D, 0, 0)` with `+Y` up)
 *   - North Pole `(0°, +90°)` -> `(0, +R, 0)`, UV `(0.5, 1.0)`
 *   - Antimeridian `(±180°, 0°)` -> `(-R, 0, 0)`, UV `(1.0 / 0.0, 0.5)`
 * - Equirectangular texture UV `(u, v)` in `[0, 1] x [0, 1]` (`v = 1` at North Pole):
 *   - `u = (lon + 180) / 360`
 *   - `v = (lat + 90) / 180`
 *
 * Compliance guarantee: Pure mathematics only. Zero external map geometry, zero third-party textures,
 * zero hardcoded map approval numbers.
 */

export const GLOBE_CRS = 'EPSG:4326' as const;
export const DEFAULT_GLOBE_RADIUS = 1;

const DEG_TO_RAD = Math.PI / 180;
const RAD_TO_DEG = 180 / Math.PI;
const POLE_EPSILON = 1e-10;

export interface GlobeVec3 {
  x: number;
  y: number;
  z: number;
}

export interface GlobeLonLat {
  lon: number;
  lat: number;
}

export interface EquirectUV {
  u: number;
  v: number;
}

export type GlobeSiteHealthStatus = 'normal' | 'warning' | 'critical' | 'maintenance' | 'unknown';

export const GLOBE_HEALTH_SEVERITY_RANK: Readonly<Record<GlobeSiteHealthStatus, number>> = {
  critical: 4,
  warning: 3,
  normal: 2,
  maintenance: 1,
  unknown: 0,
};

export interface GlobeSiteInput {
  id: string;
  site_code?: string;
  site_name: string;
  country?: string | null;
  state_province?: string | null;
  city?: string | null;
  latitude?: number | null;
  longitude?: number | null;
  rack_count?: number;
  device_count?: number;
  used_u?: number;
  total_u?: number;
  u_utilization_pct?: number | null;
  rated_power_w?: number | null;
  measured_power_w?: number | null;
  offline_count?: number;
  health_status?: GlobeSiteHealthStatus;
}

export interface ValidatedGlobeSite {
  site: GlobeSiteInput;
  id: string;
  name: string;
  cityLabel: string;
  regionLabel: string;
  lon: number;
  lat: number;
  /** Outward unit sphere normal (radius = 1) */
  normal: GlobeVec3;
  rackCount: number;
  deviceCount: number;
  usedU: number;
  totalU: number;
  offlineCount: number;
  healthStatus: GlobeSiteHealthStatus;
}

export interface PartitionedGlobeSites {
  located: ValidatedGlobeSite[];
  unlocated: GlobeSiteInput[];
}

export interface GlobeClusterNode {
  id: string;
  label: string;
  shortLabel: string;
  lon: number;
  lat: number;
  /** Outward unit sphere normal at representative cluster position */
  normal: GlobeVec3;
  siteCount: number;
  isCluster: boolean;
  sites: ValidatedGlobeSite[];
  rackCount: number;
  deviceCount: number;
  usedU: number;
  totalU: number;
  uUtilizationPct: number | null;
  offlineCount: number;
  healthStatus: GlobeSiteHealthStatus;
  containsSelectedSite: boolean;
  containsHoveredSite: boolean;
}

export interface GlobeClusterOptions {
  /** Camera distance (for radius=1 globe) at or below which clusters split into individual sites. Default: 1.75 */
  declusterDistance?: number;
  selectedSiteId?: string | null;
  hoveredSiteId?: string | null;
  zh?: boolean;
}

export interface GlobeClusterResult {
  clusters: GlobeClusterNode[];
  locatedSiteCount: number;
  unlocatedSites: GlobeSiteInput[];
  totalInputCount: number;
  /** Angular grid cell size in degrees (`0` when fully declustered) */
  cellSizeDeg: number;
}

export interface GlobeRectBox {
  x1: number;
  y1: number;
  x2: number;
  y2: number;
}

export interface GlobeLabelCandidate {
  id: string;
  text: string;
  anchorX: number;
  anchorY: number;
  markerRadius?: number;
  priority?: number;
  healthStatus?: GlobeSiteHealthStatus;
  isSelected?: boolean;
  isHovered?: boolean;
  siteCount?: number;
  width?: number;
  height?: number;
}

export interface GlobeLabelLayoutOptions {
  viewportWidth: number;
  viewportHeight: number;
  padding?: number;
  /** Maximum non-pinned labels rendered simultaneously to prevent visual clutter. Default: 28 */
  maxLabels?: number;
  /** Minimum pixel clearance between placed label boxes. Default: 6 */
  gap?: number;
}

export interface PlacedGlobeLabel {
  id: string;
  text: string;
  anchorX: number;
  anchorY: number;
  /** Center X of label box */
  x: number;
  /** Center Y of label box */
  y: number;
  box: GlobeRectBox;
  offsetX: number;
  offsetY: number;
  needsLeaderLine: boolean;
  isSelected: boolean;
  isHovered: boolean;
}

export interface ProjectedScreenPoint {
  x: number;
  y: number;
  ndcZ: number;
  inFrustum: boolean;
}

function normalizeZero(n: number): number {
  return Math.abs(n) < 1e-15 ? 0 : n;
}

function clamp(v: number, min: number, max: number): number {
  return v < min ? min : v > max ? max : v;
}

function safeNonNegInt(v: unknown): number {
  return typeof v === 'number' && Number.isFinite(v) && v > 0 ? Math.floor(v) : 0;
}

/**
 * Strict WGS84 coordinate validator.
 * Rejects NaN, Infinity, null, undefined, non-numbers, and out-of-range coordinates.
 */
export function isValidGlobeCoord(lon: unknown, lat: unknown): boolean {
  if (typeof lon !== 'number' || typeof lat !== 'number') return false;
  if (!Number.isFinite(lon) || !Number.isFinite(lat)) return false;
  return lon >= -180 && lon <= 180 && lat >= -90 && lat <= 90;
}

/**
 * Converts WGS84 (lon, lat in degrees) to Three.js right-handed sphere coordinates `(x, y, z)`.
 * Matches `THREE.SphereGeometry` UV mapping identically without mirroring or longitude reversal.
 */
export function lonLatToSphereVec3(
  lon: number,
  lat: number,
  radius: number = DEFAULT_GLOBE_RADIUS,
): GlobeVec3 {
  if (!isValidGlobeCoord(lon, lat)) {
    throw new RangeError(`Invalid WGS84 coordinate: lon=${String(lon)}, lat=${String(lat)}`);
  }
  if (typeof radius !== 'number' || !Number.isFinite(radius) || radius <= 0) {
    throw new RangeError(`Invalid globe radius: ${String(radius)}`);
  }

  const lonRad = lon * DEG_TO_RAD;
  const latRad = lat * DEG_TO_RAD;
  const cosLat = Math.cos(latRad);

  return {
    x: normalizeZero(radius * cosLat * Math.cos(lonRad)),
    y: normalizeZero(radius * Math.sin(latRad)),
    z: normalizeZero(-radius * cosLat * Math.sin(lonRad)),
  };
}

/**
 * Inverse transform from Three.js right-handed sphere vector `(x, y, z)` to WGS84 `(lon, lat)` in degrees.
 * Returns `lon = 0` cleanly at the North and South Poles where longitude is degenerate.
 */
export function sphereVec3ToLonLat(vec: GlobeVec3): GlobeLonLat {
  const { x, y, z } = vec;
  if (!Number.isFinite(x) || !Number.isFinite(y) || !Number.isFinite(z)) {
    throw new RangeError(`Invalid sphere vector: (${String(x)}, ${String(y)}, ${String(z)})`);
  }
  const r = Math.hypot(x, y, z);
  if (r <= 1e-15) {
    throw new RangeError('Cannot convert zero-length vector to WGS84 lon/lat');
  }

  const sinLat = clamp(y / r, -1, 1);
  const lat = normalizeZero(Math.asin(sinLat) * RAD_TO_DEG);
  const horiz = Math.hypot(x, z);
  if (horiz / r <= POLE_EPSILON) {
    return { lon: 0, lat };
  }
  const lon = normalizeZero(Math.atan2(-z, x) * RAD_TO_DEG);
  return { lon, lat };
}

/**
 * Converts WGS84 `(lon, lat)` in degrees to Three.js equirectangular texture UV `(u, v)` in `[0, 1] x [0, 1]`.
 * `u = 0` at `-180°`, `u = 0.5` at `0°`, `u = 1` at `+180°`; `v = 0` at `-90°`, `v = 1` at `+90°`.
 */
export function lonLatToEquirectUV(lon: number, lat: number): EquirectUV {
  if (!isValidGlobeCoord(lon, lat)) {
    throw new RangeError(`Invalid WGS84 coordinate: lon=${String(lon)}, lat=${String(lat)}`);
  }
  return {
    u: normalizeZero((lon + 180) / 360),
    v: normalizeZero((lat + 90) / 180),
  };
}

/**
 * Inverse equirectangular UV `(u, v)` in `[0, 1] x [0, 1]` to WGS84 `(lon, lat)` in degrees.
 */
export function equirectUVToLonLat(u: number, v: number): GlobeLonLat {
  if (!Number.isFinite(u) || !Number.isFinite(v) || u < 0 || u > 1 || v < 0 || v > 1) {
    throw new RangeError(`Invalid equirectangular UV: u=${String(u)}, v=${String(v)}`);
  }
  return {
    lon: normalizeZero(u * 360 - 180),
    lat: normalizeZero(v * 180 - 90),
  };
}

/**
 * Great-circle angular distance in radians between two valid WGS84 coordinates (Haversine formula).
 */
export function greatCircleDistanceRad(a: GlobeLonLat, b: GlobeLonLat): number {
  const lat1 = a.lat * DEG_TO_RAD;
  const lat2 = b.lat * DEG_TO_RAD;
  const dLat = (b.lat - a.lat) * DEG_TO_RAD;
  const dLon = (b.lon - a.lon) * DEG_TO_RAD;
  const sinDLat = Math.sin(dLat * 0.5);
  const sinDLon = Math.sin(dLon * 0.5);
  const h = sinDLat * sinDLat + Math.cos(lat1) * Math.cos(lat2) * sinDLon * sinDLon;
  return 2 * Math.asin(Math.sqrt(clamp(h, 0, 1)));
}

/**
 * Computes the perspective horizon dot-product threshold for a sphere of `radius`
 * viewed from `cameraDistance` (> radius), plus a small grazing safety margin.
 */
export function computePerspectiveHorizonDot(
  cameraDistance: number,
  radius: number = DEFAULT_GLOBE_RADIUS,
  safetyMargin: number = 0.03,
): number {
  if (!Number.isFinite(cameraDistance) || !Number.isFinite(radius) || radius <= 0) {
    return safetyMargin;
  }
  if (cameraDistance <= radius) {
    return 0.99;
  }
  return clamp(radius / cameraDistance + safetyMargin, safetyMargin, 0.95);
}

/**
 * Backface / horizon visibility test (T47).
 * Returns `true` strictly when the outward surface normal faces the camera beyond `horizonMargin`.
 * Far-side and grazing-limb points return `false` so they are hidden and non-clickable.
 */
export function isPointVisibleOnGlobe(
  pointNormal: GlobeVec3,
  cameraDir: GlobeVec3,
  horizonMargin: number = 0.05,
): boolean {
  const pLen = Math.hypot(pointNormal.x, pointNormal.y, pointNormal.z);
  const cLen = Math.hypot(cameraDir.x, cameraDir.y, cameraDir.z);
  if (!Number.isFinite(pLen) || !Number.isFinite(cLen) || pLen <= 1e-12 || cLen <= 1e-12) {
    return false;
  }
  const margin = Number.isFinite(horizonMargin) ? horizonMargin : 0.05;
  const dot =
    (pointNormal.x * cameraDir.x + pointNormal.y * cameraDir.y + pointNormal.z * cameraDir.z) /
    (pLen * cLen);
  return dot > margin;
}

/**
 * Projects a 3D world point through a column-major 4x4 view-projection matrix
 * (matching `THREE.Matrix4.elements`) into 2D viewport pixel coordinates.
 */
export function projectSpherePointToScreen(
  point: GlobeVec3,
  viewProjectionMatrix: ArrayLike<number>,
  viewportWidth: number,
  viewportHeight: number,
): ProjectedScreenPoint {
  const m = viewProjectionMatrix;
  const x = point.x;
  const y = point.y;
  const z = point.z;

  const clipX = m[0] * x + m[4] * y + m[8] * z + m[12];
  const clipY = m[1] * x + m[5] * y + m[9] * z + m[13];
  const clipZ = m[2] * x + m[6] * y + m[10] * z + m[14];
  const clipW = m[3] * x + m[7] * y + m[11] * z + m[15];

  if (!Number.isFinite(clipW) || Math.abs(clipW) <= 1e-12) {
    return { x: -9999, y: -9999, ndcZ: 2, inFrustum: false };
  }

  const invW = 1 / clipW;
  const ndcX = clipX * invW;
  const ndcY = clipY * invW;
  const ndcZ = clipZ * invW;
  const inFrustum = clipW > 0 && ndcX >= -1 && ndcX <= 1 && ndcY >= -1 && ndcY <= 1 && ndcZ >= -1 && ndcZ <= 1;

  return {
    x: (ndcX * 0.5 + 0.5) * viewportWidth,
    y: (-ndcY * 0.5 + 0.5) * viewportHeight,
    ndcZ,
    inFrustum,
  };
}

/**
 * Computes responsive camera distance so the entire globe fits comfortably inside the viewport.
 */
export function computeFitGlobeDistance(
  fovDeg: number,
  aspect: number,
  radius: number = DEFAULT_GLOBE_RADIUS,
  marginFactor: number = 1.2,
): number {
  const safeFov = clamp(Number.isFinite(fovDeg) ? fovDeg : 40, 15, 90);
  const safeAspect = clamp(Number.isFinite(aspect) && aspect > 0 ? aspect : 1.5, 0.35, 4.0);
  const halfVFov = (safeFov * 0.5) * DEG_TO_RAD;
  const halfHFov = Math.atan(Math.tan(halfVFov) * safeAspect);
  const limitingHalfFov = Math.min(halfVFov, halfHFov);
  const dist = (radius / Math.sin(limitingHalfFov)) * marginFactor;
  return clamp(dist, radius * 2.1, radius * 5.8);
}

/**
 * Honest 5-state health aggregation: critical > warning > normal > maintenance > unknown.
 */
export function aggregateGlobeHealthStatus(
  statuses: readonly GlobeSiteHealthStatus[],
): GlobeSiteHealthStatus {
  let best: GlobeSiteHealthStatus = 'unknown';
  let bestRank = 0;
  for (let i = 0; i < statuses.length; i += 1) {
    const s = statuses[i];
    const rank = GLOBE_HEALTH_SEVERITY_RANK[s] ?? 0;
    if (rank > bestRank) {
      bestRank = rank;
      best = s;
      if (bestRank === 4) break;
    }
  }
  return best;
}

/**
 * Separates valid WGS84 sites from unlocated / invalid-coordinate sites without fabricating coordinates.
 */
export function partitionGlobeSites(sites: readonly GlobeSiteInput[]): PartitionedGlobeSites {
  const located: ValidatedGlobeSite[] = [];
  const unlocated: GlobeSiteInput[] = [];

  for (let i = 0; i < sites.length; i += 1) {
    const site = sites[i];
    if (!site || !isValidGlobeCoord(site.longitude, site.latitude)) {
      if (site) unlocated.push(site);
      continue;
    }
    const lon = site.longitude as number;
    const lat = site.latitude as number;
    const normal = lonLatToSphereVec3(lon, lat, 1);
    const cityLabel = (site.city || site.state_province || site.country || site.site_name || '').trim();
    const regionLabel = (site.state_province || site.country || cityLabel).trim();

    located.push({
      site,
      id: site.id,
      name: site.site_name || site.site_code || site.id,
      cityLabel,
      regionLabel,
      lon,
      lat,
      normal,
      rackCount: safeNonNegInt(site.rack_count),
      deviceCount: safeNonNegInt(site.device_count),
      usedU: safeNonNegInt(site.used_u),
      totalU: safeNonNegInt(site.total_u),
      offlineCount: safeNonNegInt(site.offline_count),
      healthStatus: site.health_status ?? 'unknown',
    });
  }

  return { located, unlocated };
}

function resolveClusterCellSizeDeg(cameraDistance: number, declusterDistance: number): number {
  if (!Number.isFinite(cameraDistance) || cameraDistance <= declusterDistance) {
    return 0;
  }
  return clamp((cameraDistance - declusterDistance) * 4.0, 0.8, 18.0);
}

function buildClusterLabel(
  members: readonly ValidatedGlobeSite[],
  zh: boolean,
): { label: string; shortLabel: string } {
  const count = members.length;
  if (count === 1) {
    const first = members[0];
    return {
      label: first.name,
      shortLabel: first.name,
    };
  }

  const cityCounts = new Map<string, number>();
  const regionCounts = new Map<string, number>();
  for (let i = 0; i < count; i += 1) {
    const m = members[i];
    if (m.cityLabel) {
      cityCounts.set(m.cityLabel, (cityCounts.get(m.cityLabel) ?? 0) + 1);
    }
    if (m.regionLabel) {
      regionCounts.set(m.regionLabel, (regionCounts.get(m.regionLabel) ?? 0) + 1);
    }
  }

  const unitSuffix = zh ? `${count}站` : `${count}`;
  if (cityCounts.size === 1) {
    const [city] = cityCounts.keys();
    return { label: city, shortLabel: `${city} · ${unitSuffix}` };
  }
  if (regionCounts.size === 1) {
    const [region] = regionCounts.keys();
    return { label: region, shortLabel: `${region} · ${unitSuffix}` };
  }

  let primaryCity = members[0].cityLabel || members[0].name;
  let maxCityCount = 0;
  for (const [city, c] of cityCounts.entries()) {
    if (c > maxCityCount) {
      maxCityCount = c;
      primaryCity = city;
    }
  }
  const label = zh ? `${primaryCity}等` : `${primaryCity}+`;
  return { label, shortLabel: `${label} · ${unitSuffix}` };
}

function buildClusterNode(
  id: string,
  members: ValidatedGlobeSite[],
  selectedSiteId: string | null | undefined,
  hoveredSiteId: string | null | undefined,
  zh: boolean,
): GlobeClusterNode {
  const count = members.length;
  let rackCount = 0;
  let deviceCount = 0;
  let usedU = 0;
  let totalU = 0;
  let offlineCount = 0;
  let containsSelectedSite = false;
  let containsHoveredSite = false;
  let bestHealth: GlobeSiteHealthStatus = 'unknown';
  let bestRank = 0;

  let nx = 0;
  let ny = 0;
  let nz = 0;

  for (let i = 0; i < count; i += 1) {
    const m = members[i];
    rackCount += m.rackCount;
    deviceCount += m.deviceCount;
    usedU += m.usedU;
    totalU += m.totalU;
    offlineCount += m.offlineCount;
    if (selectedSiteId && m.id === selectedSiteId) containsSelectedSite = true;
    if (hoveredSiteId && m.id === hoveredSiteId) containsHoveredSite = true;
    const rank = GLOBE_HEALTH_SEVERITY_RANK[m.healthStatus] ?? 0;
    if (rank > bestRank) {
      bestRank = rank;
      bestHealth = m.healthStatus;
    }
    nx += m.normal.x;
    ny += m.normal.y;
    nz += m.normal.z;
  }

  let lon: number;
  let lat: number;
  let normal: GlobeVec3;

  if (count === 1) {
    // Exact real geographic coordinates preserved verbatim
    lon = members[0].lon;
    lat = members[0].lat;
    normal = members[0].normal;
  } else {
    const len = Math.hypot(nx, ny, nz);
    if (len > 1e-9) {
      normal = {
        x: normalizeZero(nx / len),
        y: normalizeZero(ny / len),
        z: normalizeZero(nz / len),
      };
      const geo = sphereVec3ToLonLat(normal);
      lon = geo.lon;
      lat = geo.lat;
    } else {
      lon = members[0].lon;
      lat = members[0].lat;
      normal = members[0].normal;
    }
  }

  const uUtilizationPct = totalU > 0 ? Math.round((usedU / totalU) * 1000) / 10 : null;
  const { label, shortLabel } = buildClusterLabel(members, zh);

  return {
    id,
    label,
    shortLabel,
    lon,
    lat,
    normal,
    siteCount: count,
    isCluster: count > 1,
    sites: members,
    rackCount,
    deviceCount,
    usedU,
    totalU,
    uUtilizationPct,
    offlineCount,
    healthStatus: bestHealth,
    containsSelectedSite,
    containsHoveredSite,
  };
}

/**
 * Multi-scale O(N) spatial-grid clustering for 3D Globe markers (T46, T48).
 * - Global scale (`cameraDistance > declusterDistance`): groups nearby sites into labeled city/region clusters,
 *   preserving exact total site counts (`sum(cluster.siteCount) === locatedSiteCount`).
 * - Zoomed-in scale (`cameraDistance <= declusterDistance`): splits clusters into individual sites
 *   without altering any site's real geographic coordinates.
 * - Invalid / missing coordinates are cleanly separated into `unlocatedSites`.
 */
export function clusterGlobeSites(
  sites: readonly GlobeSiteInput[],
  cameraDistance: number,
  options: GlobeClusterOptions = {},
): GlobeClusterResult {
  const declusterDistance = options.declusterDistance ?? 1.75;
  const selectedSiteId = options.selectedSiteId ?? null;
  const hoveredSiteId = options.hoveredSiteId ?? null;
  const zh = options.zh ?? true;

  const { located, unlocated } = partitionGlobeSites(sites);
  const cellSizeDeg = resolveClusterCellSizeDeg(cameraDistance, declusterDistance);

  if (located.length === 0) {
    return {
      clusters: [],
      locatedSiteCount: 0,
      unlocatedSites: unlocated,
      totalInputCount: sites.length,
      cellSizeDeg,
    };
  }

  // Zoomed-in declustered mode: every located site remains at its exact real coordinate
  if (cellSizeDeg === 0) {
    const clusters: GlobeClusterNode[] = new Array(located.length);
    for (let i = 0; i < located.length; i += 1) {
      const s = located[i];
      clusters[i] = buildClusterNode(`site:${s.id}`, [s], selectedSiteId, hoveredSiteId, zh);
    }
    return {
      clusters,
      locatedSiteCount: located.length,
      unlocatedSites: unlocated,
      totalInputCount: sites.length,
      cellSizeDeg: 0,
    };
  }

  // Global / regional scale: O(N) cosine-compensated latitude/longitude cell bucketing
  const buckets = new Map<string, ValidatedGlobeSite[]>();
  for (let i = 0; i < located.length; i += 1) {
    const s = located[i];
    const latBin = Math.floor((s.lat + 90) / cellSizeDeg);
    const cosLat = Math.max(0.2, Math.cos(s.lat * DEG_TO_RAD));
    const lonStep = Math.min(180, cellSizeDeg / cosLat);
    const lonBin = Math.floor((s.lon + 180) / lonStep);
    const key = `${latBin}:${lonBin}`;
    const bucket = buckets.get(key);
    if (bucket) {
      bucket.push(s);
    } else {
      buckets.set(key, [s]);
    }
  }

  const clusters: GlobeClusterNode[] = [];
  for (const [key, members] of buckets.entries()) {
    const nodeId = members.length === 1 ? `site:${members[0].id}` : `cluster:${key}:${members[0].id}`;
    clusters.push(buildClusterNode(nodeId, members, selectedSiteId, hoveredSiteId, zh));
  }

  return {
    clusters,
    locatedSiteCount: located.length,
    unlocatedSites: unlocated,
    totalInputCount: sites.length,
    cellSizeDeg,
  };
}

function estimateLabelWidth(text: string): number {
  let width = 18; // horizontal pill padding
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    // CJK / full-width glyphs are wider than ASCII
    width += code > 0x2e7f ? 12 : 7;
  }
  return clamp(width, 46, 220);
}

function boxesOverlap(a: GlobeRectBox, b: GlobeRectBox, gap: number): boolean {
  return !(
    a.x2 + gap <= b.x1 ||
    b.x2 + gap <= a.x1 ||
    a.y2 + gap <= b.y1 ||
    b.y2 + gap <= a.y1
  );
}

const SLOT_DIRECTIONS: ReadonlyArray<readonly [number, number]> = [
  [1, 0],     // Right
  [0.75, -1], // Top-Right
  [-0.75, -1], // Top-Left
  [-1, 0],    // Left
  [0, -1],    // Top
  [0, 1],     // Bottom
  [0.75, 1],  // Bottom-Right
  [-0.75, 1], // Bottom-Left
];

/**
 * Screen-space label collision avoidance & priority culling (T44, T46).
 * - Keeps pins anchored at true projected coordinates `(anchorX, anchorY)`.
 * - Offsets crowded labels across 8 radial candidate slots and culls colliding lower-priority labels.
 * - Guarantees `isSelected` and `isHovered` labels always receive top placement priority.
 */
export function layoutGlobeLabels(
  candidates: readonly GlobeLabelCandidate[],
  options: GlobeLabelLayoutOptions,
): PlacedGlobeLabel[] {
  const {
    viewportWidth,
    viewportHeight,
    padding = 10,
    maxLabels = 28,
    gap = 6,
  } = options;

  if (candidates.length === 0 || viewportWidth <= padding * 2 || viewportHeight <= padding * 2) {
    return [];
  }

  // Pre-filter to viewport-bounded finite anchors so sorting ignores offscreen candidates
  const inBounds: GlobeLabelCandidate[] = [];
  for (let i = 0; i < candidates.length; i += 1) {
    const c = candidates[i];
    if (
      !Number.isFinite(c.anchorX) ||
      !Number.isFinite(c.anchorY) ||
      c.anchorX < -24 ||
      c.anchorX > viewportWidth + 24 ||
      c.anchorY < -24 ||
      c.anchorY > viewportHeight + 24
    ) {
      continue;
    }
    inBounds.push(c);
  }

  inBounds.sort((a, b) => {
    if (Boolean(a.isSelected) !== Boolean(b.isSelected)) return a.isSelected ? -1 : 1;
    if (Boolean(a.isHovered) !== Boolean(b.isHovered)) return a.isHovered ? -1 : 1;
    const rankA = GLOBE_HEALTH_SEVERITY_RANK[a.healthStatus ?? 'unknown'] ?? 0;
    const rankB = GLOBE_HEALTH_SEVERITY_RANK[b.healthStatus ?? 'unknown'] ?? 0;
    if (rankA !== rankB) return rankB - rankA;
    const countDiff = (b.siteCount ?? 1) - (a.siteCount ?? 1);
    if (countDiff !== 0) return countDiff;
    const prioDiff = (b.priority ?? 0) - (a.priority ?? 0);
    if (prioDiff !== 0) return prioDiff;
    return a.id < b.id ? -1 : a.id > b.id ? 1 : 0;
  });

  const placed: PlacedGlobeLabel[] = [];
  let nonPinnedCount = 0;

  for (let i = 0; i < inBounds.length; i += 1) {
    const c = inBounds[i];
    const isSelected = Boolean(c.isSelected);
    const isHovered = Boolean(c.isHovered);
    const isPinned = isSelected || isHovered;

    if (!isPinned && nonPinnedCount >= maxLabels) {
      // Since pinned candidates are sorted first, once cap is reached we can stop immediately!
      break;
    }

    const w = c.width ?? estimateLabelWidth(c.text);
    const h = c.height ?? 24;
    const halfW = w * 0.5;
    const halfH = h * 0.5;
    const markerR = c.markerRadius ?? 7;

    let chosen: PlacedGlobeLabel | null = null;
    const rings = isPinned ? [1, 1.85] : [1];

    for (let rIdx = 0; rIdx < rings.length && !chosen; rIdx += 1) {
      const ringScale = rings[rIdx];
      const distX = (markerR + halfW + 8) * ringScale;
      const distY = (markerR + halfH + 6) * ringScale;

      for (let dIdx = 0; dIdx < SLOT_DIRECTIONS.length; dIdx += 1) {
        const [dx, dy] = SLOT_DIRECTIONS[dIdx];
        const cx = c.anchorX + dx * distX;
        const cy = c.anchorY + dy * distY;
        const box: GlobeRectBox = {
          x1: cx - halfW,
          y1: cy - halfH,
          x2: cx + halfW,
          y2: cy + halfH,
        };

        if (
          box.x1 < padding ||
          box.y1 < padding ||
          box.x2 > viewportWidth - padding ||
          box.y2 > viewportHeight - padding
        ) {
          continue;
        }

        let collides = false;
        for (let pIdx = 0; pIdx < placed.length; pIdx += 1) {
          if (boxesOverlap(box, placed[pIdx].box, gap)) {
            collides = true;
            break;
          }
        }

        if (!collides) {
          chosen = {
            id: c.id,
            text: c.text,
            anchorX: c.anchorX,
            anchorY: c.anchorY,
            x: cx,
            y: cy,
            box,
            offsetX: cx - c.anchorX,
            offsetY: cy - c.anchorY,
            needsLeaderLine: rIdx > 0 || dIdx >= 4,
            isSelected,
            isHovered,
          };
          break;
        }
      }
    }

    // Selected/hovered label is guaranteed visible even in an extreme corner overlap
    if (!chosen && isPinned) {
      const cx = clamp(c.anchorX + markerR + halfW + 8, padding + halfW, viewportWidth - padding - halfW);
      const cy = clamp(c.anchorY - markerR - halfH - 6, padding + halfH, viewportHeight - padding - halfH);
      chosen = {
        id: c.id,
        text: c.text,
        anchorX: c.anchorX,
        anchorY: c.anchorY,
        x: cx,
        y: cy,
        box: { x1: cx - halfW, y1: cy - halfH, x2: cx + halfW, y2: cy + halfH },
        offsetX: cx - c.anchorX,
        offsetY: cy - c.anchorY,
        needsLeaderLine: true,
        isSelected,
        isHovered,
      };
    }

    if (chosen) {
      placed.push(chosen);
      if (!isPinned) nonPinnedCount += 1;
    }
  }

  return placed;
}
