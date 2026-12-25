import React from 'react';
import { describe, expect, it, vi } from 'vitest';
import { cleanup, fireEvent, render, screen } from '@testing-library/react';
import * as THREE from 'three';
import { CompliantGlobeView } from './CompliantGlobeView';
import {
  DEFAULT_GLOBE_RADIUS, GLOBE_CRS, aggregateGlobeHealthStatus, clusterGlobeSites,
  computeFitGlobeDistance, computePerspectiveHorizonDot, equirectUVToLonLat,
  greatCircleDistanceRad, isPointVisibleOnGlobe, isValidGlobeCoord, layoutGlobeLabels,
  lonLatToEquirectUV, lonLatToSphereVec3, partitionGlobeSites, projectSpherePointToScreen,
  sphereVec3ToLonLat, type GlobeLabelCandidate, type GlobeSiteHealthStatus, type GlobeSiteInput,
} from './globeProjection';

const cross3 = (a: { x: number; y: number; z: number }, b: { x: number; y: number; z: number }) => ({ x: a.y * b.z - a.z * b.y, y: a.z * b.x - a.x * b.z, z: a.x * b.y - a.y * b.x });
const dot3 = (a: { x: number; y: number; z: number }, b: { x: number; y: number; z: number }) => a.x * b.x + a.y * b.y + a.z * b.z;
const normalize3 = (v: { x: number; y: number; z: number }) => { const l = Math.hypot(v.x, v.y, v.z); return { x: v.x / l, y: v.y / l, z: v.z / l }; };
const expectVecClose = (v: { x: number; y: number; z: number }, x: number, y: number, z: number, digits = 12) => {
  expect(v.x).toBeCloseTo(x, digits);
  expect(v.y).toBeCloseTo(y, digits);
  expect(v.z).toBeCloseTo(z, digits);
};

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
  return Array.from({ length: count }, (_, i) => {
    const hub = hubs[i % hubs.length];
    const seedA = ((i * 1103515245 + 12345) & 0x7fffffff) / 0x7fffffff;
    const seedB = ((i * 214013 + 2531011) & 0x7fffffff) / 0x7fffffff;
    const totalU = 42 * (2 + (i % 6));
    return {
      id: `site-${i + 1}`, site_code: `DC-${String(i + 1).padStart(4, '0')}`, site_name: `${hub.city}机房-${i + 1}`,
      country: hub.country, state_province: hub.region, city: hub.city,
      longitude: Math.max(-179.5, Math.min(179.5, hub.lon + (seedA - 0.5) * 3.6)),
      latitude: Math.max(-85, Math.min(85, hub.lat + (seedB - 0.5) * 2.4)),
      rack_count: 2 + (i % 8), device_count: 10 + (i % 24),
      used_u: Math.floor(totalU * (0.3 + (i % 7) * 0.09)), total_u: totalU,
      offline_count: i % 19 === 0 ? 1 : 0, health_status: statuses[i % statuses.length],
    };
  });
}

describe('globeProjection — T45 WGS84 <-> Three.js sphere & equirectangular UV math', () => {
  it('declares explicit EPSG:4326 WGS84 CRS and exact cardinal / pole / antimeridian mappings', () => {
    expect(GLOBE_CRS).toBe('EPSG:4326');
    expect(DEFAULT_GLOBE_RADIUS).toBe(1);
    const cases: Array<[number, number, number, [number, number, number], { u: number; v: number }, { lon: number; lat: number } | null]> = [
      [0, 0, 2, [2, 0, 0], { u: 0.5, v: 0.5 }, null],
      [0, 90, 1, [0, 1, 0], { u: 0.5, v: 1 }, { lon: 0, lat: 90 }],
      [0, -90, 1, [0, -1, 0], { u: 0.5, v: 0 }, { lon: 0, lat: -90 }],
      [180, 0, 1, [-1, 0, 0], { u: 1, v: 0.5 }, null],
      [-180, 0, 1, [-1, 0, 0], { u: 0, v: 0.5 }, null],
    ];
    for (const [lon, lat, r, xyz, uv, roundTrip] of cases) {
      const vec = lonLatToSphereVec3(lon, lat, r);
      expectVecClose(vec, xyz[0], xyz[1], xyz[2]);
      expect(lonLatToEquirectUV(lon, lat)).toEqual(uv);
      if (roundTrip) expect(sphereVec3ToLonLat(vec)).toEqual(roundTrip);
    }
  });

  it('round-trips Beijing, Wuhan, Shanghai and global landmarks with machine precision and zero mirroring', () => {
    const landmarks = [
      { lon: 116.4074, lat: 39.9042 }, { lon: 114.3055, lat: 30.5928 }, { lon: 121.4737, lat: 31.2304 },
      { lon: -0.1276, lat: 51.5072 }, { lon: -74.006, lat: 40.7128 }, { lon: 151.2093, lat: -33.8688 }, { lon: -46.6333, lat: -23.5505 },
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
      const phi = uv.u * Math.PI * 2;
      const theta = (1 - uv.v) * Math.PI;
      expectVecClose(vec, -1.5 * Math.cos(phi) * Math.sin(theta), 1.5 * Math.cos(theta), 1.5 * Math.sin(phi) * Math.sin(theta));
    }
    const camPos = lonLatToSphereVec3(115, 32, 3.5);
    const forward = normalize3({ x: -camPos.x, y: -camPos.y, z: -camPos.z });
    const camRight = normalize3(cross3(forward, { x: 0, y: 1, z: 0 }));
    const camUp = normalize3(cross3(camRight, forward));
    const [beijing, wuhan, shanghai] = [lonLatToSphereVec3(116.4074, 39.9042, 1), lonLatToSphereVec3(114.3055, 30.5928, 1), lonLatToSphereVec3(121.4737, 31.2304, 1)];
    expect(dot3(shanghai, camRight)).toBeGreaterThan(dot3(beijing, camRight));
    expect(dot3(beijing, camRight)).toBeGreaterThan(dot3(wuhan, camRight));
    expect(dot3(beijing, camUp)).toBeGreaterThan(dot3(shanghai, camUp));
    expect(dot3(shanghai, camUp)).toBeGreaterThan(dot3(wuhan, camUp));
    const distKm = greatCircleDistanceRad({ lon: 116.4074, lat: 39.9042 }, { lon: 121.4737, lat: 31.2304 }) * 6371;
    expect(distKm).toBeGreaterThan(1040);
    expect(distKm).toBeLessThan(1100);
  });
});

describe('globeProjection — T46/T47/T48 validation, backface occlusion, clustering & labels', () => {
  it('strictly validates WGS84 coordinates and separates unlocated sites without fabricating coordinates', () => {
    const coordCases: Array<[unknown, unknown, boolean]> = [
      [116.4074, 39.9042, true], [-180, -90, true], [180, 90, true],
      [NaN, 30, false], [116, NaN, false], [Infinity, 30, false], [116, -Infinity, false],
      [null, 30, false], [116, undefined, false], ['116.4', '39.9', false],
      [180.001, 0, false], [-181, 0, false], [0, 90.001, false], [0, -91, false],
    ];
    for (const [lon, lat, expected] of coordCases) expect(isValidGlobeCoord(lon, lat)).toBe(expected);
    const { located, unlocated } = partitionGlobeSites([
      { id: 'bj', site_name: '北京核心', city: '北京', longitude: 116.4074, latitude: 39.9042, rack_count: 10 },
      { id: 'missing', site_name: '待补坐标站点', longitude: null, latitude: null },
      { id: 'nan', site_name: '异常NaN站点', longitude: Number.NaN, latitude: 31.2 },
      { id: 'oob', site_name: '越界站点', longitude: 210, latitude: 45 },
      { id: 'inf', site_name: '无穷站点', longitude: 120, latitude: Number.POSITIVE_INFINITY },
    ]);
    expect(located.map((s) => s.id)).toEqual(['bj']);
    expect(unlocated.map((s) => s.id)).toEqual(['missing', 'nan', 'oob', 'inf']);
  });

  it('T47: hides far-side and grazing-limb points via backface/horizon occlusion', () => {
    const cameraAtEastAsia = lonLatToSphereVec3(116.4074, 39.9042, 3.4);
    const horizonDot = computePerspectiveHorizonDot(3.4, 1, 0.03);
    const checks: Array<[ReturnType<typeof lonLatToSphereVec3>, boolean, boolean]> = [
      [lonLatToSphereVec3(116.4074, 39.9042, 1), true, true],
      [lonLatToSphereVec3(121.4737, 31.2304, 1), true, true],
      [lonLatToSphereVec3(-63.5926, -39.9042, 1), false, true],
      [lonLatToSphereVec3(-46.6333, -23.5505, 1), false, true],
      [lonLatToSphereVec3(116.4074 - 90, 0, 1), false, true],
      [{ x: 0, y: 0, z: 0 }, false, false],
    ];
    for (const [pt, expected, useHorizon] of checks) {
      expect(useHorizon ? isPointVisibleOnGlobe(pt, cameraAtEastAsia, horizonDot) : isPointVisibleOnGlobe(pt, cameraAtEastAsia)).toBe(expected);
    }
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
    const globalResult = clusterGlobeSites(sites, 3.6, { selectedSiteId: 'bj-2', zh: true });
    expect(globalResult.locatedSiteCount).toBe(5);
    expect(globalResult.unlocatedSites).toHaveLength(1);
    expect(globalResult.clusters.reduce((acc, c) => acc + c.siteCount, 0)).toBe(5);
    const beijingCluster = globalResult.clusters.find((c) => c.containsSelectedSite);
    expect(beijingCluster).toBeDefined();
    expect(beijingCluster?.siteCount).toBe(3);
    expect(beijingCluster?.shortLabel).toBe('北京 · 3站');
    expect(beijingCluster?.rackCount).toBe(25);
    expect(beijingCluster?.healthStatus).toBe('critical');
    expect(aggregateGlobeHealthStatus(['unknown', 'maintenance', 'normal'])).toBe('normal');
    expect(aggregateGlobeHealthStatus(['maintenance', 'critical'])).toBe('critical');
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
    const crowded: GlobeLabelCandidate[] = Array.from({ length: 40 }, (_, i) => ({
      id: `lbl-${i}`, text: `机房节点-${i}`, anchorX: 400 + (i % 5) * 6, anchorY: 300 + Math.floor(i / 5) * 4,
      siteCount: i === 25 ? 1 : 3, isSelected: i === 25, isHovered: i === 30,
    }));
    const placed = layoutGlobeLabels(crowded, { viewportWidth: 960, viewportHeight: 600, maxLabels: 20, gap: 4 });
    const selected = placed.find((p) => p.id === 'lbl-25');
    const hovered = placed.find((p) => p.id === 'lbl-30');
    expect(selected).toBeDefined();
    expect(hovered).toBeDefined();
    expect(selected?.anchorX).toBe(crowded[25].anchorX);
    expect(selected?.anchorY).toBe(crowded[25].anchorY);
    const nonPinned = placed.filter((p) => !p.isSelected && !p.isHovered);
    for (let i = 0; i < nonPinned.length; i += 1) {
      for (let j = i + 1; j < nonPinned.length; j += 1) {
        const [a, b] = [nonPinned[i].box, nonPinned[j].box];
        expect(a.x2 <= b.x1 || b.x2 <= a.x1 || a.y2 <= b.y1 || b.y2 <= a.y1).toBe(true);
      }
    }
  });

  it('computes responsive fit distance across wide and narrow aspect ratios', () => {
    const wideDist = computeFitGlobeDistance(40, 16 / 9, 1);
    expect(wideDist).toBeGreaterThan(2.5);
    expect(computeFitGlobeDistance(40, 0.75, 1)).toBeGreaterThan(wideDist);
  });
});

describe('globeProjection — T54 multi-scale performance benchmarks (3 / 100 / 1000 / 3000 sites)', () => {
  it.each([3, 100, 1000, 3000] as const)('benchmarks projection + clustering + backface culling + label layout for %i sites', (count) => {
    const sites = generateDeterministicSites(count);
    const camera = new THREE.PerspectiveCamera(40, 1280 / 720, 0.1, 100);
    const camPos = lonLatToSphereVec3(115, 32, 3.4);
    camera.position.set(camPos.x, camPos.y, camPos.z);
    camera.lookAt(0, 0, 0);
    camera.updateMatrixWorld();
    camera.updateProjectionMatrix();
    const vpMatrix = new THREE.Matrix4().multiplyMatrices(camera.projectionMatrix, camera.matrixWorldInverse);
    const horizonDot = computePerspectiveHorizonDot(3.4, 1, 0.03);
    const t0 = performance.now();
    const globalClustered = clusterGlobeSites(sites, 3.4, { selectedSiteId: 'site-1', zh: true });
    const t1 = performance.now();
    const zoomedClustered = clusterGlobeSites(sites, 1.5, { selectedSiteId: 'site-1', zh: true });
    const t2 = performance.now();
    const candidates: GlobeLabelCandidate[] = [];
    for (const c of zoomedClustered.clusters) {
      if (!isPointVisibleOnGlobe(c.normal, camPos, horizonDot)) continue;
      const sp = projectSpherePointToScreen(c.normal, vpMatrix.elements, 1280, 720);
      if (sp.inFrustum) candidates.push({ id: c.id, text: c.shortLabel, anchorX: sp.x, anchorY: sp.y, siteCount: c.siteCount, healthStatus: c.healthStatus, isSelected: c.containsSelectedSite });
    }
    const placedLabels = layoutGlobeLabels(candidates, { viewportWidth: 1280, viewportHeight: 720, maxLabels: 28 });
    const t3 = performance.now();
    const totalMs = +(t3 - t0).toFixed(2);
    console.info(`[T54 Globe Benchmark] sites=${count} | globalCluster=${+(t1 - t0).toFixed(2)}ms (clusters=${globalClustered.clusters.length}) | zoomedDecluster=${+(t2 - t1).toFixed(2)}ms | cull+project+labels=${+(t3 - t2).toFixed(2)}ms (visible=${candidates.length}, placed=${placedLabels.length}) | total=${totalMs}ms`);
    expect(globalClustered.locatedSiteCount).toBe(count);
    expect(globalClustered.clusters.reduce((sum, c) => sum + c.siteCount, 0)).toBe(count);
    expect(zoomedClustered.clusters).toHaveLength(count);
    expect(placedLabels.length).toBeGreaterThan(0);
    expect(placedLabels.length).toBeLessThanOrEqual(30);
    expect(totalMs).toBeLessThan(count <= 100 ? 60 : count <= 1000 ? 150 : 350);
  });
});

describe('CompliantGlobeView — T40/T41 fail-closed compliance & WebGL gates', () => {
  it('fails closed to compliance notice with backend blocked_reasons when enabled=false and never mounts WebGL', () => {
    const onFallbackTo2D = vi.fn();
    const { container } = render(React.createElement(CompliantGlobeView, {
      sites: generateDeterministicSites(3),
      complianceStatus: { enabled: false, reason_code: 'GLOBE_COMPLIANCE_BLOCKED', blocked_reasons: ['review_status is pending', 'missing license_evidence_ref'], approval_display: null },
      zh: true, onSelectSite: vi.fn(), onDrillToRooms: vi.fn(), onFallbackTo2D,
    }));
    expect(screen.getByTestId('globe-compliance-blocked')).toBeTruthy();
    expect(container.querySelector('canvas')).toBeNull();
    for (const reason of ['GLOBE_COMPLIANCE_BLOCKED', 'review_status is pending', 'missing license_evidence_ref']) expect(container.textContent).toContain(reason);
    expect(container.textContent).not.toMatch(/GS\(\d{4}\)/);
    fireEvent.click(screen.getByRole('button', { name: /切换至合规 2D 地图/ }));
    expect(onFallbackTo2D).toHaveBeenCalledTimes(1);
    cleanup();
  });

  it('fails closed to WebGL fallback panel when WebGL is unavailable even if complianceStatus.enabled=true', () => {
    const onFallbackTo2D = vi.fn();
    const { container } = render(React.createElement(CompliantGlobeView, {
      sites: generateDeterministicSites(3),
      complianceStatus: { enabled: true, approval_display: 'Verified Backend Source', coordinate_system: 'EPSG:4326', version: '1.0.0' },
      zh: false, onSelectSite: vi.fn(), onDrillToRooms: vi.fn(), onFallbackTo2D,
    }));
    expect(screen.getByTestId('globe-webgl-fallback')).toBeTruthy();
    expect(container.querySelector('canvas')).toBeNull();
    fireEvent.click(screen.getByRole('button', { name: /Switch to 2D Map/ }));
    expect(onFallbackTo2D).toHaveBeenCalledTimes(1);
    cleanup();
  });
});
