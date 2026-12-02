import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import * as THREE from 'three';
import { CompliantGlobeView } from './CompliantGlobeView';
import {
  DEFAULT_GLOBE_RADIUS,
  GLOBE_CRS,
  aggregateGlobeHealthStatus,
  clusterGlobeSites,
  computeFitGlobeDistance,
  computePerspectiveHorizonDot,
  equirectUVToLonLat,
  greatCircleDistanceRad,
  isPointVisibleOnGlobe,
  isValidGlobeCoord,
  layoutGlobeLabels,
  lonLatToEquirectUV,
  lonLatToSphereVec3,
  partitionGlobeSites,
  projectSpherePointToScreen,
  sphereVec3ToLonLat,
  type GlobeLabelCandidate,
  type GlobeSiteHealthStatus,
  type GlobeSiteInput,
} from './globeProjection';

function cross3(
  a: { x: number; y: number; z: number },
  b: { x: number; y: number; z: number },
) {
  return {
    x: a.y * b.z - a.z * b.y,
    y: a.z * b.x - a.x * b.z,
    z: a.x * b.y - a.y * b.x,
  };
}

function dot3(
  a: { x: number; y: number; z: number },
  b: { x: number; y: number; z: number },
) {
  return a.x * b.x + a.y * b.y + a.z * b.z;
}

function normalize3(v: { x: number; y: number; z: number }) {
  const l = Math.hypot(v.x, v.y, v.z);
  return { x: v.x / l, y: v.y / l, z: v.z / l };
}

function generateDeterministicSites(count: number): GlobeSiteInput[] {
  const hubs = [
    { city: '北京', region: '华北', country: 'CN', lon: 116.4074, lat: 39.9042 },
    { city: '武汉', region: '华中', country: 'CN', lon: 114.3055, lat: 30.5928 },
    { city: '上海', region: '华东', country: 'CN', lon: 121.4737, lat: 31.2304 },
    { city: '深圳', region: '华南', country: 'CN', lon: 114.0579, lat: 22.5431 },
    { city: '成都', region: '西南', country: 'CN', lon: 104.0668, lat: 30.5728 },
    { city: 'Singapore', region: 'APAC', country: 'SG', lon: 103.8198, lat: 1.3521 },
    { city: 'Tokyo', region: 'APAC', country: 'JP', lon: 139.6917, lat: 35.6895 },
    { city: 'Frankfurt', region: 'EMEA', country: 'DE', lon: 8.6821, lat: 50.1109 },
    { city: 'London', region: 'EMEA', country: 'GB', lon: -0.1276, lat: 51.5072 },
    { city: 'Ashburn', region: 'AMER', country: 'US', lon: -77.4874, lat: 39.0438 },
  ];
  const statuses: GlobeSiteHealthStatus[] = ['normal', 'normal', 'normal', 'warning', 'unknown', 'maintenance', 'critical'];

  const sites: GlobeSiteInput[] = new Array(count);
  for (let i = 0; i < count; i += 1) {
    const hub = hubs[i % hubs.length];
    // Deterministic LCG jitter within ~1.8° around each hub so clusters form realistically
    const seedA = ((i * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
    const seedB = ((i * 214013 + 2531011) & 0x7fffffff) / 0x7fffffff;
    const lon = Math.max(-179.5, Math.min(179.5, hub.lon + (seedA - 0.5) * 3.6));
    const lat = Math.max(-85, Math.min(85, hub.lat + (seedB - 0.5) * 2.4));
    const totalU = 42 * (2 + (i % 6));
    const usedU = Math.floor(totalU * (0.3 + (i % 7) * 0.09));

    sites[i] = {
      id: `site-${i + 1}`,
      site_code: `DC-${String(i + 1).padStart(4, '0')}`,
      site_name: `${hub.city}机房-${i + 1}`,
      country: hub.country,
      state_province: hub.region,
      city: hub.city,
      longitude: lon,
      latitude: lat,
      rack_count: 2 + (i % 8),
      device_count: 10 + (i % 24),
      used_u: usedU,
      total_u: totalU,
      offline_count: i % 19 === 0 ? 1 : 0,
      health_status: statuses[i % statuses.length],
    };
  }
  return sites;
}

describe('globeProjection — T45 WGS84 <-> Three.js sphere & equirectangular UV math', () => {
  it('declares explicit EPSG:4326 WGS84 CRS and exact cardinal / pole / antimeridian mappings', () => {
    expect(GLOBE_CRS).toBe('EPSG:4326');
    expect(DEFAULT_GLOBE_RADIUS).toBe(1);

    // Equator + Prime Meridian (0, 0) -> (+R, 0, 0), UV (0.5, 0.5)
    const eqPrime = lonLatToSphereVec3(0, 0, 2);
    expect(eqPrime.x).toBeCloseTo(2, 12);
    expect(eqPrime.y).toBeCloseTo(0, 12);
    expect(eqPrime.z).toBeCloseTo(0, 12);
    expect(lonLatToEquirectUV(0, 0)).toEqual({ u: 0.5, v: 0.5 });

    // North Pole (0, +90) -> (0, +R, 0), UV (0.5, 1)
    const northPole = lonLatToSphereVec3(0, 90, 1);
    expect(northPole.x).toBeCloseTo(0, 12);
    expect(northPole.y).toBeCloseTo(1, 12);
    expect(northPole.z).toBeCloseTo(0, 12);
    expect(lonLatToEquirectUV(0, 90)).toEqual({ u: 0.5, v: 1 });
    expect(sphereVec3ToLonLat(northPole)).toEqual({ lon: 0, lat: 90 });

    // South Pole (0, -90) -> (0, -R, 0), UV (0.5, 0)
    const southPole = lonLatToSphereVec3(0, -90, 1);
    expect(southPole.x).toBeCloseTo(0, 12);
    expect(southPole.y).toBeCloseTo(-1, 12);
    expect(southPole.z).toBeCloseTo(0, 12);
    expect(lonLatToEquirectUV(0, -90)).toEqual({ u: 0.5, v: 0 });
    expect(sphereVec3ToLonLat(southPole)).toEqual({ lon: 0, lat: -90 });

    // Antimeridian (+180, 0) and (-180, 0) converge to (-R, 0, 0)
    const antiPos = lonLatToSphereVec3(180, 0, 1);
    const antiNeg = lonLatToSphereVec3(-180, 0, 1);
    expect(antiPos.x).toBeCloseTo(-1, 12);
    expect(antiPos.y).toBeCloseTo(0, 12);
    expect(antiPos.z).toBeCloseTo(0, 12);
    expect(antiNeg.x).toBeCloseTo(-1, 12);
    expect(antiNeg.y).toBeCloseTo(0, 12);
    expect(antiNeg.z).toBeCloseTo(0, 12);
    expect(lonLatToEquirectUV(180, 0)).toEqual({ u: 1, v: 0.5 });
    expect(lonLatToEquirectUV(-180, 0)).toEqual({ u: 0, v: 0.5 });
  });

  it('round-trips Beijing, Wuhan, Shanghai and global landmarks with machine precision and zero mirroring', () => {
    const landmarks = [
      { name: 'Beijing', lon: 116.4074, lat: 39.9042 },
      { name: 'Wuhan', lon: 114.3055, lat: 30.5928 },
      { name: 'Shanghai', lon: 121.4737, lat: 31.2304 },
      { name: 'London', lon: -0.1276, lat: 51.5072 },
      { name: 'NewYork', lon: -74.006, lat: 40.7128 },
      { name: 'Sydney', lon: 151.2093, lat: -33.8688 },
      { name: 'SaoPaulo', lon: -46.6333, lat: -23.5505 },
    ];

    for (const pt of landmarks) {
      const vec = lonLatToSphereVec3(pt.lon, pt.lat, 1.5);
      expect(Math.hypot(vec.x, vec.y, vec.z)).toBeCloseTo(1.5, 12);

      const back = sphereVec3ToLonLat(vec);
      expect(back.lon).toBeCloseTo(pt.lon, 10);
      expect(back.lat).toBeCloseTo(pt.lat, 10);

      const uv = lonLatToEquirectUV(pt.lon, pt.lat);
      const backUv = equirectUVToLonLat(uv.u, uv.v);
      expect(backUv.lon).toBeCloseTo(pt.lon, 10);
      expect(backUv.lat).toBeCloseTo(pt.lat, 10);

      // Verify exact algebraic identity with THREE.SphereGeometry vertex equation
      const phi = uv.u * Math.PI * 2;
      const theta = (1 - uv.v) * Math.PI;
      const threeX = -1.5 * Math.cos(phi) * Math.sin(theta);
      const threeY = 1.5 * Math.cos(theta);
      const threeZ = 1.5 * Math.sin(phi) * Math.sin(theta);
      expect(vec.x).toBeCloseTo(threeX, 12);
      expect(vec.y).toBeCloseTo(threeY, 12);
      expect(vec.z).toBeCloseTo(threeZ, 12);
    }

    // Verify no mirroring / longitude reversal when viewing East Asia from outside the globe
    const camPos = lonLatToSphereVec3(115, 32, 3.5);
    const forward = normalize3({ x: -camPos.x, y: -camPos.y, z: -camPos.z });
    const worldUp = { x: 0, y: 1, z: 0 };
    const camRight = normalize3(cross3(forward, worldUp));
    const camUp = normalize3(cross3(camRight, forward));

    const beijing = lonLatToSphereVec3(116.4074, 39.9042, 1);
    const wuhan = lonLatToSphereVec3(114.3055, 30.5928, 1);
    const shanghai = lonLatToSphereVec3(121.4737, 31.2304, 1);

    // East is positive along camRight: Shanghai (121.47E) > Beijing (116.41E) > Wuhan (114.31E)
    expect(dot3(shanghai, camRight)).toBeGreaterThan(dot3(beijing, camRight));
    expect(dot3(beijing, camRight)).toBeGreaterThan(dot3(wuhan, camRight));

    // North is positive along camUp: Beijing (39.90N) > Shanghai (31.23N) > Wuhan (30.59N)
    expect(dot3(beijing, camUp)).toBeGreaterThan(dot3(shanghai, camUp));
    expect(dot3(shanghai, camUp)).toBeGreaterThan(dot3(wuhan, camUp));

    // Sanity check great-circle distance Beijing <-> Shanghai (~1068 km ≈ 0.1676 rad)
    const distKm = greatCircleDistanceRad(
      { lon: 116.4074, lat: 39.9042 },
      { lon: 121.4737, lat: 31.2304 },
    ) * 6371;
    expect(distKm).toBeGreaterThan(1040);
    expect(distKm).toBeLessThan(1100);
  });
});

describe('globeProjection — T46/T47/T48 validation, backface occlusion, clustering & labels', () => {
  it('strictly validates WGS84 coordinates and separates unlocated sites without fabricating coordinates', () => {
    expect(isValidGlobeCoord(116.4074, 39.9042)).toBe(true);
    expect(isValidGlobeCoord(-180, -90)).toBe(true);
    expect(isValidGlobeCoord(180, 90)).toBe(true);

    expect(isValidGlobeCoord(NaN, 30)).toBe(false);
    expect(isValidGlobeCoord(116, NaN)).toBe(false);
    expect(isValidGlobeCoord(Infinity, 30)).toBe(false);
    expect(isValidGlobeCoord(116, -Infinity)).toBe(false);
    expect(isValidGlobeCoord(null, 30)).toBe(false);
    expect(isValidGlobeCoord(116, undefined)).toBe(false);
    expect(isValidGlobeCoord('116.4', '39.9')).toBe(false);
    expect(isValidGlobeCoord(180.001, 0)).toBe(false);
    expect(isValidGlobeCoord(-181, 0)).toBe(false);
    expect(isValidGlobeCoord(0, 90.001)).toBe(false);
    expect(isValidGlobeCoord(0, -91)).toBe(false);

    const mixed: GlobeSiteInput[] = [
      { id: 'bj', site_name: '北京核心', city: '北京', longitude: 116.4074, latitude: 39.9042, rack_count: 10 },
      { id: 'missing', site_name: '待补坐标站点', longitude: null, latitude: null },
      { id: 'nan', site_name: '异常NaN站点', longitude: Number.NaN, latitude: 31.2 },
      { id: 'oob', site_name: '越界站点', longitude: 210, latitude: 45 },
      { id: 'inf', site_name: '无穷站点', longitude: 120, latitude: Number.POSITIVE_INFINITY },
    ];

    const { located, unlocated } = partitionGlobeSites(mixed);
    expect(located.map((s) => s.id)).toEqual(['bj']);
    expect(unlocated.map((s) => s.id)).toEqual(['missing', 'nan', 'oob', 'inf']);
  });

  it('T47: hides far-side and grazing-limb points via backface/horizon occlusion', () => {
    const cameraAtEastAsia = lonLatToSphereVec3(116.4074, 39.9042, 3.4);
    const horizonDot = computePerspectiveHorizonDot(3.4, 1, 0.03);

    const beijingNormal = lonLatToSphereVec3(116.4074, 39.9042, 1);
    const shanghaiNormal = lonLatToSphereVec3(121.4737, 31.2304, 1);
    const buenosAiresAntipode = lonLatToSphereVec3(-63.5926, -39.9042, 1); // exact opposite side of Beijing!
    const saoPauloFarSide = lonLatToSphereVec3(-46.6333, -23.5505, 1);
    const limbPoint = lonLatToSphereVec3(116.4074 - 90, 0, 1);

    expect(isPointVisibleOnGlobe(beijingNormal, cameraAtEastAsia, horizonDot)).toBe(true);
    expect(isPointVisibleOnGlobe(shanghaiNormal, cameraAtEastAsia, horizonDot)).toBe(true);
    expect(isPointVisibleOnGlobe(buenosAiresAntipode, cameraAtEastAsia, horizonDot)).toBe(false);
    expect(isPointVisibleOnGlobe(saoPauloFarSide, cameraAtEastAsia, horizonDot)).toBe(false);
    expect(isPointVisibleOnGlobe(limbPoint, cameraAtEastAsia, horizonDot)).toBe(false);
    expect(isPointVisibleOnGlobe({ x: 0, y: 0, z: 0 }, cameraAtEastAsia)).toBe(false);
  });

  it('T46/T48: multi-scale clustering preserves exact total counts and splits without altering real coordinates', () => {
    const sites: GlobeSiteInput[] = [
      { id: 'bj-1', site_name: '北京亦庄DC1', city: '北京', state_province: '北京', longitude: 116.51, latitude: 39.79, rack_count: 12, used_u: 200, total_u: 500, health_status: 'normal' },
      { id: 'bj-2', site_name: '北京海淀DC2', city: '北京', state_province: '北京', longitude: 116.30, latitude: 39.96, rack_count: 8, used_u: 100, total_u: 300, health_status: 'critical' },
      { id: 'bj-3', site_name: '北京朝阳DC3', city: '北京', state_province: '北京', longitude: 116.46, latitude: 39.92, rack_count: 5, used_u: 50, total_u: 200, health_status: 'maintenance' },
      { id: 'wh-1', site_name: '武汉光谷DC1', city: '武汉', state_province: '湖北', longitude: 114.41, latitude: 30.50, rack_count: 6, used_u: 0, total_u: 252, health_status: 'unknown' },
      { id: 'sh-1', site_name: '上海张江DC1', city: '上海', state_province: '上海', longitude: 121.60, latitude: 31.20, rack_count: 14, used_u: 420, total_u: 588, health_status: 'warning' },
      { id: 'invalid-1', site_name: '无坐标站点', longitude: null, latitude: null },
    ];

    // Global scale (cameraDistance = 3.6): Beijing's 3 sites cluster into 1 Beijing cluster
    const globalResult = clusterGlobeSites(sites, 3.6, { selectedSiteId: 'bj-2', zh: true });
    expect(globalResult.locatedSiteCount).toBe(5);
    expect(globalResult.unlocatedSites).toHaveLength(1);
    const totalClusteredSites = globalResult.clusters.reduce((acc, c) => acc + c.siteCount, 0);
    expect(totalClusteredSites).toBe(5);

    const beijingCluster = globalResult.clusters.find((c) => c.containsSelectedSite);
    expect(beijingCluster).toBeDefined();
    expect(beijingCluster?.siteCount).toBe(3);
    expect(beijingCluster?.shortLabel).toBe('北京 · 3站');
    expect(beijingCluster?.rackCount).toBe(25);
    // Honest 5-state health: critical is never masked by maintenance or normal
    expect(beijingCluster?.healthStatus).toBe('critical');
    expect(aggregateGlobeHealthStatus(['unknown', 'maintenance', 'normal'])).toBe('normal');
    expect(aggregateGlobeHealthStatus(['maintenance', 'critical'])).toBe('critical');

    // Zoomed-in scale (cameraDistance = 1.55 <= 1.75): splits into 5 individual sites at EXACT real coords
    const zoomedResult = clusterGlobeSites(sites, 1.55, { selectedSiteId: 'bj-2', zh: true });
    expect(zoomedResult.cellSizeDeg).toBe(0);
    expect(zoomedResult.clusters).toHaveLength(5);
    for (const orig of sites.slice(0, 5)) {
      const node = zoomedResult.clusters.find((c) => c.sites[0].id === orig.id);
      expect(node).toBeDefined();
      expect(node?.lon).toBe(orig.longitude);
      expect(node?.lat).toBe(orig.latitude);
    }
  });

  it('T44/T46: screen-space label layout avoids overlaps, preserves true pin anchors, and pins selected/hovered', () => {
    const crowded: GlobeLabelCandidate[] = [];
    for (let i = 0; i < 40; i += 1) {
      crowded.push({
        id: `lbl-${i}`,
        text: `机房节点-${i}`,
        anchorX: 400 + (i % 5) * 6,
        anchorY: 300 + Math.floor(i / 5) * 4,
        siteCount: i === 25 ? 1 : 3,
        isSelected: i === 25,
        isHovered: i === 30,
      });
    }

    const placed = layoutGlobeLabels(crowded, {
      viewportWidth: 960,
      viewportHeight: 600,
      maxLabels: 20,
      gap: 4,
    });

    // Selected and hovered MUST be placed even in crowded overlap
    const selected = placed.find((p) => p.id === 'lbl-25');
    const hovered = placed.find((p) => p.id === 'lbl-30');
    expect(selected).toBeDefined();
    expect(hovered).toBeDefined();

    // Pin anchors stay untouched at true projected coordinates
    expect(selected?.anchorX).toBe(crowded[25].anchorX);
    expect(selected?.anchorY).toBe(crowded[25].anchorY);

    // Non-pinned placed labels have zero AABB overlaps with each other
    const nonPinned = placed.filter((p) => !p.isSelected && !p.isHovered);
    for (let i = 0; i < nonPinned.length; i += 1) {
      for (let j = i + 1; j < nonPinned.length; j += 1) {
        const a = nonPinned[i].box;
        const b = nonPinned[j].box;
        const separated = a.x2 <= b.x1 || b.x2 <= a.x1 || a.y2 <= b.y1 || b.y2 <= a.y1;
        expect(separated).toBe(true);
      }
    }
  });

  it('computes responsive fit distance across wide and narrow aspect ratios', () => {
    const wideDist = computeFitGlobeDistance(40, 16 / 9, 1);
    const narrowDist = computeFitGlobeDistance(40, 0.75, 1);
    expect(wideDist).toBeGreaterThan(2.5);
    expect(narrowDist).toBeGreaterThan(wideDist);
  });
});

describe('globeProjection — T54 multi-scale performance benchmarks (3 / 100 / 1000 / 3000 sites)', () => {
  const scales = [3, 100, 1000, 3000] as const;

  for (const count of scales) {
    it(`benchmarks projection + clustering + backface culling + label layout for ${count} sites`, () => {
      const sites = generateDeterministicSites(count);

      // Set up a real Three.js perspective camera looking at East Asia
      const camera = new THREE.PerspectiveCamera(40, 1280 / 720, 0.1, 100);
      const camPos = lonLatToSphereVec3(115, 32, 3.4);
      camera.position.set(camPos.x, camPos.y, camPos.z);
      camera.lookAt(0, 0, 0);
      camera.updateMatrixWorld();
      camera.updateProjectionMatrix();
      const vpMatrix = new THREE.Matrix4().multiplyMatrices(
        camera.projectionMatrix,
        camera.matrixWorldInverse,
      );
      const horizonDot = computePerspectiveHorizonDot(3.4, 1, 0.03);

      const t0 = performance.now();

      // 1. Global scale clustering (includes WGS84 validation + spherical projection)
      const globalClustered = clusterGlobeSites(sites, 3.4, {
        selectedSiteId: 'site-1',
        zh: true,
      });

      const t1 = performance.now();

      // 2. Zoomed-in declustered projection
      const zoomedClustered = clusterGlobeSites(sites, 1.5, {
        selectedSiteId: 'site-1',
        zh: true,
      });

      const t2 = performance.now();

      // 3. Backface culling + screen-space projection + label collision layout on zoomed-in scale (worst-case density)
      const candidates: GlobeLabelCandidate[] = [];
      for (let i = 0; i < zoomedClustered.clusters.length; i += 1) {
        const c = zoomedClustered.clusters[i];
        if (!isPointVisibleOnGlobe(c.normal, camPos, horizonDot)) continue;
        const sp = projectSpherePointToScreen(c.normal, vpMatrix.elements, 1280, 720);
        if (!sp.inFrustum) continue;
        candidates.push({
          id: c.id,
          text: c.shortLabel,
          anchorX: sp.x,
          anchorY: sp.y,
          siteCount: c.siteCount,
          healthStatus: c.healthStatus,
          isSelected: c.containsSelectedSite,
        });
      }
      const placedLabels = layoutGlobeLabels(candidates, {
        viewportWidth: 1280,
        viewportHeight: 720,
        maxLabels: 28,
      });

      const t3 = performance.now();

      const globalMs = +(t1 - t0).toFixed(2);
      const zoomedMs = +(t2 - t1).toFixed(2);
      const labelMs = +(t3 - t2).toFixed(2);
      const totalMs = +(t3 - t0).toFixed(2);

      console.info(
        `[T54 Globe Benchmark] sites=${count} | globalCluster=${globalMs}ms (clusters=${globalClustered.clusters.length}) | zoomedDecluster=${zoomedMs}ms | cull+project+labels=${labelMs}ms (visible=${candidates.length}, placed=${placedLabels.length}) | total=${totalMs}ms`,
      );

      // Exact count preservation invariants at every scale
      expect(globalClustered.locatedSiteCount).toBe(count);
      expect(globalClustered.clusters.reduce((sum, c) => sum + c.siteCount, 0)).toBe(count);
      expect(zoomedClustered.clusters).toHaveLength(count);
      expect(placedLabels.length).toBeGreaterThan(0);
      expect(placedLabels.length).toBeLessThanOrEqual(30);

      // Performance budget (generous enough for slower CI while verifying O(N) efficiency)
      const maxTotalMs = count <= 100 ? 60 : count <= 1000 ? 150 : 350;
      expect(totalMs).toBeLessThan(maxTotalMs);
    });
  }
});

describe('CompliantGlobeView — T40/T41 fail-closed compliance & WebGL gates', () => {
  it('fails closed to compliance notice with backend blocked_reasons when enabled=false and never mounts WebGL', () => {
    const onFallbackTo2D = vi.fn();
    const { container } = render(
      React.createElement(CompliantGlobeView, {
        sites: generateDeterministicSites(3),
        complianceStatus: {
          enabled: false,
          reason_code: 'GLOBE_COMPLIANCE_BLOCKED',
          blocked_reasons: ['review_status is pending', 'missing license_evidence_ref'],
          approval_display: null,
        },
        zh: true,
        onSelectSite: vi.fn(),
        onDrillToRooms: vi.fn(),
        onFallbackTo2D,
      }),
    );

    expect(screen.getByTestId('globe-compliance-blocked')).toBeTruthy();
    expect(container.querySelector('canvas')).toBeNull();
    expect(container.textContent).toContain('GLOBE_COMPLIANCE_BLOCKED');
    expect(container.textContent).toContain('review_status is pending');
    expect(container.textContent).toContain('missing license_evidence_ref');
    // Must NEVER fabricate a hardcoded GS approval number
    expect(container.textContent).not.toMatch(/GS\(\d{4}\)/);

    fireEvent.click(screen.getByRole('button', { name: /切换至合规 2D 地图/ }));
    expect(onFallbackTo2D).toHaveBeenCalledTimes(1);
    cleanup();
  });

  it('fails closed to WebGL fallback panel when WebGL is unavailable even if complianceStatus.enabled=true', () => {
    const onFallbackTo2D = vi.fn();
    const { container } = render(
      React.createElement(CompliantGlobeView, {
        sites: generateDeterministicSites(3),
        complianceStatus: {
          enabled: true,
          approval_display: 'Verified Backend Source',
          coordinate_system: 'EPSG:4326',
          version: '1.0.0',
        },
        zh: false,
        onSelectSite: vi.fn(),
        onDrillToRooms: vi.fn(),
        onFallbackTo2D,
      }),
    );

    expect(screen.getByTestId('globe-webgl-fallback')).toBeTruthy();
    expect(container.querySelector('canvas')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Switch to 2D Map/ }));
    expect(onFallbackTo2D).toHaveBeenCalledTimes(1);
    cleanup();
  });
});
