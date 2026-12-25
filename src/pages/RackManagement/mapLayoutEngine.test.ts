import { describe, expect, it } from 'vitest';
import {
  boxesOverlap, buildMapClusters, clampViewportPan, computeAntimeridianLonSpan,
  computeFitViewport, computeSpiderfyPositions, layoutMapLabels,
  type LabelCandidateInput, type RectBox,
} from './mapLayoutEngine';
import { resolveSiteGeo, type ResolvedSiteGeo } from './siteGeoResolver';
import type { RackSummary } from './types';

const makeProjection = (width = 960, height = 520) => ([lon, lat]: [number, number]): [number, number] => [((lon + 180) / 360) * width, ((90 - lat) / 180) * height];
const makeChinaProjection = (width = 960, height = 520) => ([lon, lat]: [number, number]): [number, number] => [((lon - 73) / 62) * (width - 120) + 40, ((54 - lat) / 36) * (height - 40) + 20];
const makeRack = (id: string, siteId: string, usedU = 10, offline = 0): RackSummary => ({
  id, name: id, site_id: siteId, total_u: 42, used_u: usedU, device_count: 4,
  power_capacity_watts: 6000, power_used_watts: 1500, offline_device_count: offline,
  health_status: offline > 0 ? 'offline' : 'healthy',
} as RackSummary);

describe('mapLayoutEngine', () => {
  it('T01: keeps distinct Chinese cities separate in china mode and preserves exact deduplicated totals', () => {
    const rawSites = [
      resolveSiteGeo({ id: 'bj-1', site_code: 'BJ1', site_name: '北京亦庄一中心', city: '北京市', adcode: '110000' }, [makeRack('r1', 'bj-1', 12)]),
      resolveSiteGeo({ id: 'wh-1', site_code: 'WH1', site_name: '武汉光谷中心', city: '武汉市', adcode: '420100' }, [makeRack('r2', 'wh-1', 20, 1)]),
      resolveSiteGeo({ id: 'sh-1', site_code: 'SH1', site_name: '上海张江中心', city: '上海市', adcode: '310000' }, [makeRack('r3', 'sh-1', 15)]),
      resolveSiteGeo({ id: 'sz-1', site_code: 'SZ1', site_name: '苏州工业园中心', city: '苏州市', adcode: '320500' }, [makeRack('r4', 'sz-1', 8)]),
      resolveSiteGeo({ id: 'sh-1', site_code: 'SH1', site_name: '上海张江中心', city: '上海市', adcode: '310000' }, [makeRack('r3', 'sh-1', 15)]),
      resolveSiteGeo({ id: 'unloc-1', site_code: 'U1', site_name: '待补录站点' }, [makeRack('r5', 'unloc-1', 5)]),
    ];
    const res = buildMapClusters({ sites: rawSites, mapScope: 'china', zoom: 1, panX: 0, panY: 0, projection: makeChinaProjection(), zh: true });
    expect(res.clusters).toHaveLength(4);
    expect(res.clusters.every((c) => !c.isMultiCity)).toBe(true);
    expect(res.unlocatedSites).toHaveLength(1);
    expect(res.clusters.reduce((s, c) => s + c.siteCount, 0) + res.unlocatedSites.length).toBe(res.totals.siteCount);
    expect(res.totals.siteCount).toBe(5);
    expect(res.clusters.reduce((s, c) => s + c.rackCount, 0) + res.unlocatedSites.reduce((s, u) => s + u.rackCount, 0)).toBe(res.totals.rackCount);
    expect(res.totals.rackCount).toBe(5);
    expect(res.clusters.find((c) => c.sites[0].site.id === 'bj-1')?.shortLabel).toBe('北京 · 1站');
  });

  it('preserves 未配置城市 and Unspecified City labels without stripping trailing 市', () => {
    const zhRes = buildMapClusters({ sites: [resolveSiteGeo({ id: 'no-city-zh', site_code: 'NCZ', site_name: 'No City ZH', latitude: 31.2, longitude: 108.9 }, [makeRack('r1', 'no-city-zh', 4)])], mapScope: 'china', zoom: 1, panX: 0, panY: 0, projection: makeChinaProjection(), zh: true });
    expect(zhRes.clusters[0]?.label).toBe('未配置城市');
    expect(zhRes.clusters[0]?.shortLabel).toBe('未配置城市 · 1站');
    const enRes = buildMapClusters({ sites: [resolveSiteGeo({ id: 'no-city-en', site_code: 'NCE', site_name: 'No City EN', latitude: 31.2, longitude: 108.9 }, [makeRack('r2', 'no-city-en', 4)], false)], mapScope: 'china', zoom: 1, panX: 0, panY: 0, projection: makeChinaProjection(), zh: false });
    expect(enRes.clusters[0]?.label).toBe('Unspecified City');
    expect(enRes.clusters[0]?.shortLabel).toBe('Unspecified City · 1');
  });

  it('T02: clusters nearby cities in world mode at low zoom and splits them when zoomed in', () => {
    const sites = [['sh-1', 'SH1', '上海'], ['sz-1', 'SZ1', '苏州'], ['hz-1', 'HZ1', '杭州'], ['lon-1', 'LON1', 'London']].map(
      ([id, code, city]) => resolveSiteGeo({ id, site_code: code, site_name: `${code}-DC`, city }, [makeRack(`r-${id}`, id)]),
    );
    const lowZoom = buildMapClusters({ sites, mapScope: 'world', zoom: 1, panX: 0, panY: 0, projection: makeProjection(), worldClusterRadiusPx: 40, worldDeclusterZoom: 2.6 });
    expect(lowZoom.clusters).toHaveLength(2);
    const eastChina = lowZoom.clusters.find((c) => c.isMultiCity);
    expect(eastChina).toBeDefined();
    expect(eastChina?.cityCount).toBe(3);
    expect(eastChina?.siteCount).toBe(3);
    const highZoom = buildMapClusters({ sites, mapScope: 'world', zoom: 3.0, panX: 0, panY: 0, projection: makeProjection(), worldClusterRadiusPx: 40, worldDeclusterZoom: 2.6 });
    expect(highZoom.clusters).toHaveLength(4);
    expect(highZoom.clusters.every((c) => !c.isMultiCity)).toBe(true);
  });

  it('T03: computes non-overlapping spiderfy positions for coincident sites without mutating original coordinates', () => {
    const s1 = resolveSiteGeo({ id: 'c1', site_code: 'C1', site_name: 'Coincident-1', latitude: 30.5931, longitude: 114.3054, city: '武汉' });
    const s2 = resolveSiteGeo({ id: 'c2', site_code: 'C2', site_name: 'Coincident-2', latitude: 30.5931, longitude: 114.3054, city: '武汉' });
    expect(buildMapClusters({ sites: [s1, s2], mapScope: 'china', zoom: 1, panX: 0, panY: 0, projection: makeChinaProjection() }).clusters[0].hasCoincidentCoords).toBe(true);
    const pts6 = computeSpiderfyPositions(6, 400, 300, 30);
    expect(pts6).toHaveLength(6);
    for (let i = 0; i < pts6.length; i++) {
      expect(Math.hypot(pts6[i].x - 400, pts6[i].y - 300)).toBeCloseTo(30, 3);
      for (let j = i + 1; j < pts6.length; j++) expect(Math.hypot(pts6[i].x - pts6[j].x, pts6[i].y - pts6[j].y)).toBeGreaterThan(25);
    }
    expect(computeSpiderfyPositions(12, 400, 300, 26)).toHaveLength(12);
    expect(s1.lon).toBe(114.3054);
    expect(s1.lat).toBe(30.5931);
  });

  it('T06: places labels using 8 directions without overlaps, respects obstacles & priority, and sets leaderLine on diagonals', () => {
    const obstacles: RectBox[] = [{ x1: 314, y1: 242, x2: 360, y2: 258 }, { x1: 240, y1: 242, x2: 286, y2: 258 }, { x1: 290, y1: 218, x2: 310, y2: 236 }, { x1: 290, y1: 264, x2: 310, y2: 282 }];
    const diagRes = layoutMapLabels({ candidates: [{ id: 'diag-site', text: '测试站点 · 1站', anchorX: 300, anchorY: 250, kind: 'site', isSelected: true }], viewportWidth: 960, viewportHeight: 520, obstacles });
    expect(diagRes.placed).toHaveLength(1);
    expect(['TR', 'TL', 'BR', 'BL']).toContain(diagRes.placed[0].direction);
    expect(diagRes.placed[0].leaderLine).toBe(true);
    expect(diagRes.placed[0].leaderFrom).not.toBeNull();
    expect(diagRes.placed[0].leaderTo).not.toBeNull();
    for (const ob of obstacles) expect(boxesOverlap(diagRes.placed[0].box, ob)).toBe(false);
    const crowded: LabelCandidateInput[] = [
      { id: 'geo-1', text: '湖北省', anchorX: 480, anchorY: 260, kind: 'geo' },
      { id: 'norm-1', text: '普通站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', healthStatus: 'normal' },
      { id: 'warn-1', text: '告警站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', healthStatus: 'warning' },
      { id: 'crit-1', text: '故障站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', healthStatus: 'critical' },
      { id: 'hov-1', text: '悬停站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', isHovered: true },
      { id: 'sel-1', text: '选中站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', isSelected: true },
    ];
    const crowdRes = layoutMapLabels({ candidates: crowded, viewportWidth: 960, viewportHeight: 520 });
    expect(crowdRes.placed.slice(0, 3).map(p => p.id)).toEqual(['sel-1', 'hov-1', 'crit-1']);
    for (let i = 0; i < crowdRes.placed.length; i++) {
      for (let j = i + 1; j < crowdRes.placed.length; j++) expect(boxesOverlap(crowdRes.placed[i].box, crowdRes.placed[j].box)).toBe(false);
    }
  });

  it('T13: clamps pan cleanly and adapts computeFitViewport across container sizes and single/empty inputs', () => {
    expect(clampViewportPan(-500, 100, 1.0, 960, 520)).toEqual({ panX: 0, panY: 0 });
    expect(clampViewportPan(-2000, 50, 2.0, 960, 520)).toEqual({ panX: -960, panY: 0 });
    expect(clampViewportPan(-300, -200, 2.0, 960, 520)).toEqual({ panX: -300, panY: -200 });
    const proj = makeChinaProjection(1366, 768);
    expect(computeFitViewport({ points: [], projection: proj, width: 1366, height: 768, mapScope: 'china' })).toMatchObject({ zoom: 1, panX: 0, panY: 0 });
    const singleFit = computeFitViewport({ points: [{ lon: 114.3054, lat: 30.5931 }], projection: proj, width: 1366, height: 768, mapScope: 'china', singlePointMaxZoom: 2.5 });
    expect(singleFit.zoom).toBeLessThanOrEqual(2.5);
    expect(singleFit.panX).toBeLessThanOrEqual(0);
    expect(singleFit.panY).toBeLessThanOrEqual(0);
    const multiFit = computeFitViewport({
      points: [{ lon: 116.4074, lat: 39.9042 }, { lon: 114.3054, lat: 30.5931 }, { lon: 121.4737, lat: 31.2304 }],
      projection: makeChinaProjection(1920, 1080), width: 1920, height: 1080, mapScope: 'china',
      obstacles: [{ x1: 1790, y1: 900, x2: 1908, y2: 1060 }],
    });
    expect(multiFit.zoom).toBeGreaterThanOrEqual(1);
    expect(multiFit.zoom).toBeLessThanOrEqual(4);
  });

  it('T19: handles antimeridian / international date-line spanning sites cleanly in world mode', () => {
    const pacific = computeAntimeridianLonSpan([139.6917, -118.2437]);
    expect(pacific.crossesAntimeridian).toBe(true);
    expect(pacific.spanDeg).toBeCloseTo(102.06, 1);
    const fijiHonolulu = computeAntimeridianLonSpan([178.4, -157.8]);
    expect(fijiHonolulu.crossesAntimeridian).toBe(true);
    expect(fijiHonolulu.spanDeg).toBeCloseTo(23.8, 1);
    const eurasia = computeAntimeridianLonSpan([8.6821, 116.4074]);
    expect(eurasia.crossesAntimeridian).toBe(false);
    expect(eurasia.spanDeg).toBeCloseTo(107.73, 1);
    const worldFit = computeFitViewport({ points: [{ lon: 178.4, lat: -18.1 }, { lon: -157.8, lat: 21.3 }], projection: makeProjection(1280, 640), width: 1280, height: 640, mapScope: 'world' });
    expect(worldFit.crossesAntimeridian).toBe(true);
    expect(worldFit.zoom).toBe(1);
  });

  it('T16: benchmarks buildMapClusters + layoutMapLabels for 100, 1000, and 3000 sites', () => {
    const proj = makeProjection(1440, 820);
    const results: Record<number, { clusterMs: number; labelMs: number; totalMs: number; clusters: number; placed: number }> = {};
    for (const n of [100, 1000, 3000] as const) {
      const sites: ResolvedSiteGeo[] = Array.from({ length: n }, (_, i) => resolveSiteGeo(
        { id: `bench-${i}`, site_code: `B${i}`, site_name: `Site-${i}`, city: `City-${i % 400}`, latitude: -50 + ((i * 31.719) % 115), longitude: -170 + ((i * 73.137) % 340) },
        [makeRack(`r-${i}`, `bench-${i}`, 12, i % 25 === 0 ? 1 : 0)],
      ));
      const t0 = performance.now();
      const clusterRes = buildMapClusters({ sites, mapScope: 'world', zoom: 1.2, panX: 0, panY: 0, projection: proj });
      const t1 = performance.now();
      const labelRes = layoutMapLabels({
        candidates: clusterRes.clusters.map((c) => ({ id: c.id, text: c.shortLabel, anchorX: c.sx, anchorY: c.sy, kind: 'site' as const, healthStatus: c.healthStatus, weight: c.siteCount })),
        viewportWidth: 1440, viewportHeight: 820,
      });
      const t2 = performance.now();
      results[n] = { clusterMs: Number((t1 - t0).toFixed(2)), labelMs: Number((t2 - t1).toFixed(2)), totalMs: Number((t2 - t0).toFixed(2)), clusters: clusterRes.clusters.length, placed: labelRes.placed.length };
      expect(clusterRes.totals.siteCount).toBe(n);
      expect(clusterRes.clusters.reduce((s, c) => s + c.siteCount, 0)).toBe(n);
      expect(t2 - t0).toBeLessThan(500);
    }
    console.info('[T16 Benchmark] 100/1000/3000 sites:', JSON.stringify(results));
  });
});
