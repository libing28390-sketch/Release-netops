import { describe, expect, it } from 'vitest';
import {
  boxesOverlap,
  buildMapClusters,
  clampViewportPan,
  computeAntimeridianLonSpan,
  computeFitViewport,
  computeSpiderfyPositions,
  layoutMapLabels,
  type LabelCandidateInput,
  type RectBox,
} from './mapLayoutEngine';
import { resolveSiteGeo, type ResolvedSiteGeo } from './siteGeoResolver';
import type { RackSummary } from './types';

function makeProjection(width = 960, height = 520) {
  // Simple deterministic equirectangular projection for unit tests
  return ([lon, lat]: [number, number]): [number, number] => [
    ((lon + 180) / 360) * width,
    ((90 - lat) / 180) * height,
  ];
}

function makeChinaProjection(width = 960, height = 520) {
  // Focused China bounding box [73..135]E, [18..54]N
  return ([lon, lat]: [number, number]): [number, number] => [
    ((lon - 73) / (135 - 73)) * (width - 120) + 40,
    ((54 - lat) / (54 - 18)) * (height - 40) + 20,
  ];
}

function makeRack(id: string, siteId: string, usedU = 10, offline = 0): RackSummary {
  return {
    id,
    name: id,
    site_id: siteId,
    total_u: 42,
    used_u: usedU,
    device_count: 4,
    power_capacity_watts: 6000,
    power_used_watts: 1500,
    offline_device_count: offline,
    health_status: offline > 0 ? 'offline' : 'healthy',
  } as RackSummary;
}

describe('mapLayoutEngine', () => {
  // MAP-001 / T01 / T02 / T03
  it('T01: keeps distinct Chinese cities separate in china mode and preserves exact deduplicated totals', () => {
    const rawSites = [
      resolveSiteGeo({ id: 'bj-1', site_code: 'BJ1', site_name: '北京亦庄一中心', city: '北京市', adcode: '110000' }, [makeRack('r1', 'bj-1', 12)]),
      resolveSiteGeo({ id: 'wh-1', site_code: 'WH1', site_name: '武汉光谷中心', city: '武汉市', adcode: '420100' }, [makeRack('r2', 'wh-1', 20, 1)]),
      resolveSiteGeo({ id: 'sh-1', site_code: 'SH1', site_name: '上海张江中心', city: '上海市', adcode: '310000' }, [makeRack('r3', 'sh-1', 15)]),
      resolveSiteGeo({ id: 'sz-1', site_code: 'SZ1', site_name: '苏州工业园中心', city: '苏州市', adcode: '320500' }, [makeRack('r4', 'sz-1', 8)]),
      // Duplicate of sh-1 should be deduplicated
      resolveSiteGeo({ id: 'sh-1', site_code: 'SH1', site_name: '上海张江中心', city: '上海市', adcode: '310000' }, [makeRack('r3', 'sh-1', 15)]),
      // Unlocated site
      resolveSiteGeo({ id: 'unloc-1', site_code: 'U1', site_name: '待补录站点' }, [makeRack('r5', 'unloc-1', 5)]),
    ];

    const res = buildMapClusters({
      sites: rawSites,
      mapScope: 'china',
      zoom: 1,
      panX: 0,
      panY: 0,
      projection: makeChinaProjection(),
      zh: true,
    });

    // Shanghai and Suzhou MUST stay separate in china mode (strictly grouped by city/adcode)
    expect(res.clusters).toHaveLength(4);
    expect(res.clusters.every((c) => !c.isMultiCity)).toBe(true);
    expect(res.unlocatedSites).toHaveLength(1);

    // 100% conservation of totals before/after clustering (after dedup)
    const sumClusterSites = res.clusters.reduce((s, c) => s + c.siteCount, 0);
    const sumClusterRacks = res.clusters.reduce((s, c) => s + c.rackCount, 0);
    const sumUnlocRacks = res.unlocatedSites.reduce((s, u) => s + u.rackCount, 0);
    expect(sumClusterSites + res.unlocatedSites.length).toBe(res.totals.siteCount);
    expect(res.totals.siteCount).toBe(5);
    expect(sumClusterRacks + sumUnlocRacks).toBe(res.totals.rackCount);
    expect(res.totals.rackCount).toBe(5);

    // Concise labels with zero duplicate counts
    const bjCluster = res.clusters.find((c) => c.sites[0].site.id === 'bj-1');
    expect(bjCluster?.shortLabel).toBe('北京 · 1站');
  });

  it('T02: clusters nearby cities in world mode at low zoom and splits them when zoomed in', () => {
    const sites = [
      resolveSiteGeo({ id: 'sh-1', site_code: 'SH1', site_name: 'SH-DC', city: '上海' }, [makeRack('r1', 'sh-1')]),
      resolveSiteGeo({ id: 'sz-1', site_code: 'SZ1', site_name: 'SZ-DC', city: '苏州' }, [makeRack('r2', 'sz-1')]),
      resolveSiteGeo({ id: 'hz-1', site_code: 'HZ1', site_name: 'HZ-DC', city: '杭州' }, [makeRack('r3', 'hz-1')]),
      resolveSiteGeo({ id: 'lon-1', site_code: 'LON1', site_name: 'LON-DC', city: 'London' }, [makeRack('r4', 'lon-1')]),
    ];

    const lowZoom = buildMapClusters({
      sites,
      mapScope: 'world',
      zoom: 1,
      panX: 0,
      panY: 0,
      projection: makeProjection(),
      worldClusterRadiusPx: 40,
      worldDeclusterZoom: 2.6,
    });

    // Shanghai + Suzhou + Hangzhou are within 40px on a 960x520 world map -> merged into 1 multi-city cluster; London stays separate
    expect(lowZoom.clusters).toHaveLength(2);
    const eastChina = lowZoom.clusters.find((c) => c.isMultiCity);
    expect(eastChina).toBeDefined();
    expect(eastChina?.cityCount).toBe(3);
    expect(eastChina?.siteCount).toBe(3);

    const highZoom = buildMapClusters({
      sites,
      mapScope: 'world',
      zoom: 3.0,
      panX: 0,
      panY: 0,
      projection: makeProjection(),
      worldClusterRadiusPx: 40,
      worldDeclusterZoom: 2.6,
    });
    expect(highZoom.clusters).toHaveLength(4);
    expect(highZoom.clusters.every((c) => !c.isMultiCity)).toBe(true);
  });

  it('T03: computes non-overlapping spiderfy positions for coincident sites without mutating original coordinates', () => {
    const s1 = resolveSiteGeo({ id: 'c1', site_code: 'C1', site_name: 'Coincident-1', latitude: 30.5931, longitude: 114.3054, city: '武汉' });
    const s2 = resolveSiteGeo({ id: 'c2', site_code: 'C2', site_name: 'Coincident-2', latitude: 30.5931, longitude: 114.3054, city: '武汉' });
    const res = buildMapClusters({
      sites: [s1, s2],
      mapScope: 'china',
      zoom: 1,
      panX: 0,
      panY: 0,
      projection: makeChinaProjection(),
    });
    expect(res.clusters[0].hasCoincidentCoords).toBe(true);

    const pts6 = computeSpiderfyPositions(6, 400, 300, 30);
    expect(pts6).toHaveLength(6);
    for (let i = 0; i < pts6.length; i++) {
      expect(Math.hypot(pts6[i].x - 400, pts6[i].y - 300)).toBeCloseTo(30, 3);
      for (let j = i + 1; j < pts6.length; j++) {
        expect(Math.hypot(pts6[i].x - pts6[j].x, pts6[i].y - pts6[j].y)).toBeGreaterThan(25);
      }
    }

    const pts12 = computeSpiderfyPositions(12, 400, 300, 26);
    expect(pts12).toHaveLength(12);
    // Original site coords remain untouched
    expect(s1.lon).toBe(114.3054);
    expect(s1.lat).toBe(30.5931);
  });

  // MAP-002 / T06: 8-direction collision-free label placement, priority, obstacles, leader lines
  it('T06: places labels using 8 directions without overlaps, respects obstacles & priority, and sets leaderLine on diagonals', () => {
    const obstacles: RectBox[] = [
      // Block strictly the 4 cardinal slots (R, L, T, B) while keeping diagonal quadrants open
      { x1: 314, y1: 242, x2: 360, y2: 258 }, // blocks R
      { x1: 240, y1: 242, x2: 286, y2: 258 }, // blocks L
      { x1: 290, y1: 218, x2: 310, y2: 236 }, // blocks T
      { x1: 290, y1: 264, x2: 310, y2: 282 }, // blocks B
    ];

    const candidates: LabelCandidateInput[] = [
      { id: 'diag-site', text: '测试站点 · 1站', anchorX: 300, anchorY: 250, kind: 'site', isSelected: true },
    ];

    const diagRes = layoutMapLabels({
      candidates,
      viewportWidth: 960,
      viewportHeight: 520,
      obstacles,
    });
    expect(diagRes.placed).toHaveLength(1);
    expect(['TR', 'TL', 'BR', 'BL']).toContain(diagRes.placed[0].direction);
    expect(diagRes.placed[0].leaderLine).toBe(true);
    expect(diagRes.placed[0].leaderFrom).not.toBeNull();
    expect(diagRes.placed[0].leaderTo).not.toBeNull();
    for (const ob of obstacles) {
      expect(boxesOverlap(diagRes.placed[0].box, ob)).toBe(false);
    }

    // Priority test: crowded cluster around (480, 260)
    const crowded: LabelCandidateInput[] = [
      { id: 'geo-1', text: '湖北省', anchorX: 480, anchorY: 260, kind: 'geo' },
      { id: 'norm-1', text: '普通站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', healthStatus: 'normal' },
      { id: 'warn-1', text: '告警站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', healthStatus: 'warning' },
      { id: 'crit-1', text: '故障站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', healthStatus: 'critical' },
      { id: 'hov-1', text: '悬停站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', isHovered: true },
      { id: 'sel-1', text: '选中站点 · 1站', anchorX: 480, anchorY: 260, kind: 'site', isSelected: true },
    ];

    const crowdRes = layoutMapLabels({
      candidates: crowded,
      viewportWidth: 960,
      viewportHeight: 520,
    });
    // Priority ordering: selected first, then hovered, critical, warning, normal...
    expect(crowdRes.placed[0].id).toBe('sel-1');
    expect(crowdRes.placed[1].id).toBe('hov-1');
    expect(crowdRes.placed[2].id).toBe('crit-1');

    // Verify ZERO pairwise overlap among all placed boxes
    for (let i = 0; i < crowdRes.placed.length; i++) {
      for (let j = i + 1; j < crowdRes.placed.length; j++) {
        expect(boxesOverlap(crowdRes.placed[i].box, crowdRes.placed[j].box)).toBe(false);
      }
    }
  });

  // MAP-003 / T13 / T19: Responsive viewport, bounded pan, single-point zoom cap, antimeridian
  it('T13: clamps pan cleanly and adapts computeFitViewport across container sizes and single/empty inputs', () => {
    expect(clampViewportPan(-500, 100, 1.0, 960, 520)).toEqual({ panX: 0, panY: 0 });
    expect(clampViewportPan(-2000, 50, 2.0, 960, 520)).toEqual({ panX: -960, panY: 0 });
    expect(clampViewportPan(-300, -200, 2.0, 960, 520)).toEqual({ panX: -300, panY: -200 });

    const proj = makeChinaProjection(1366, 768);
    const emptyFit = computeFitViewport({
      points: [],
      projection: proj,
      width: 1366,
      height: 768,
      mapScope: 'china',
    });
    expect(emptyFit).toMatchObject({ zoom: 1, panX: 0, panY: 0 });

    const singleFit = computeFitViewport({
      points: [{ lon: 114.3054, lat: 30.5931 }],
      projection: proj,
      width: 1366,
      height: 768,
      mapScope: 'china',
      singlePointMaxZoom: 2.5,
    });
    expect(singleFit.zoom).toBeLessThanOrEqual(2.5);
    expect(singleFit.panX).toBeLessThanOrEqual(0);
    expect(singleFit.panY).toBeLessThanOrEqual(0);

    const multiFit = computeFitViewport({
      points: [
        { lon: 116.4074, lat: 39.9042 },
        { lon: 114.3054, lat: 30.5931 },
        { lon: 121.4737, lat: 31.2304 },
      ],
      projection: makeChinaProjection(1920, 1080),
      width: 1920,
      height: 1080,
      mapScope: 'china',
      obstacles: [{ x1: 1790, y1: 900, x2: 1908, y2: 1060 }], // South China Sea inset
    });
    expect(multiFit.zoom).toBeGreaterThanOrEqual(1);
    expect(multiFit.zoom).toBeLessThanOrEqual(4);
  });

  it('T19: handles antimeridian / international date-line spanning sites cleanly in world mode', () => {
    // Tokyo (139.69°E) and Los Angeles (-118.24°W): Pacific arc is ~102°, not 258°
    const pacific = computeAntimeridianLonSpan([139.6917, -118.2437]);
    expect(pacific.crossesAntimeridian).toBe(true);
    expect(pacific.spanDeg).toBeCloseTo(102.06, 1);

    // Fiji (178.4°E) and Honolulu (-157.8°W): Pacific arc is ~23.8°
    const fijiHonolulu = computeAntimeridianLonSpan([178.4, -157.8]);
    expect(fijiHonolulu.crossesAntimeridian).toBe(true);
    expect(fijiHonolulu.spanDeg).toBeCloseTo(23.8, 1);

    // Europe + China (8.68°E, 116.4°E): does NOT cross antimeridian
    const eurasia = computeAntimeridianLonSpan([8.6821, 116.4074]);
    expect(eurasia.crossesAntimeridian).toBe(false);
    expect(eurasia.spanDeg).toBeCloseTo(107.73, 1);

    // World fit viewport with Atlantic-centered equirectangular projection detects antimeridian split
    const worldFit = computeFitViewport({
      points: [
        { lon: 178.4, lat: -18.1 },
        { lon: -157.8, lat: 21.3 },
      ],
      projection: makeProjection(1280, 640),
      width: 1280,
      height: 640,
      mapScope: 'world',
    });
    expect(worldFit.crossesAntimeridian).toBe(true);
    expect(worldFit.zoom).toBe(1);
  });

  // T16: Performance benchmark for 100, 1,000, and 3,000 sites
  it('T16: benchmarks buildMapClusters + layoutMapLabels for 100, 1000, and 3000 sites', () => {
    const proj = makeProjection(1440, 820);
    const counts = [100, 1000, 3000] as const;
    const results: Record<number, { clusterMs: number; labelMs: number; totalMs: number; clusters: number; placed: number }> = {};

    for (const n of counts) {
      const sites: ResolvedSiteGeo[] = [];
      for (let i = 0; i < n; i++) {
        // Deterministic pseudo-random spread across globe
        const lon = -170 + ((i * 73.137) % 340);
        const lat = -50 + ((i * 31.719) % 115);
        sites.push(
          resolveSiteGeo(
            {
              id: `bench-${i}`,
              site_code: `B${i}`,
              site_name: `Site-${i}`,
              city: `City-${i % 400}`,
              latitude: lat,
              longitude: lon,
            },
            [makeRack(`r-${i}`, `bench-${i}`, 12, i % 25 === 0 ? 1 : 0)],
          ),
        );
      }

      const t0 = performance.now();
      const clusterRes = buildMapClusters({
        sites,
        mapScope: 'world',
        zoom: 1.2,
        panX: 0,
        panY: 0,
        projection: proj,
      });
      const t1 = performance.now();

      const labelCandidates: LabelCandidateInput[] = clusterRes.clusters.map((c) => ({
        id: c.id,
        text: c.shortLabel,
        anchorX: c.sx,
        anchorY: c.sy,
        kind: 'site',
        healthStatus: c.healthStatus,
        weight: c.siteCount,
      }));

      const labelRes = layoutMapLabels({
        candidates: labelCandidates,
        viewportWidth: 1440,
        viewportHeight: 820,
      });
      const t2 = performance.now();

      results[n] = {
        clusterMs: Number((t1 - t0).toFixed(2)),
        labelMs: Number((t2 - t1).toFixed(2)),
        totalMs: Number((t2 - t0).toFixed(2)),
        clusters: clusterRes.clusters.length,
        placed: labelRes.placed.length,
      };

      // Verify exact conservation of site count
      expect(clusterRes.totals.siteCount).toBe(n);
      expect(clusterRes.clusters.reduce((s, c) => s + c.siteCount, 0)).toBe(n);
      // Performance budget: even 3,000 sites must complete well under 500ms
      expect(t2 - t0).toBeLessThan(500);
    }

    console.info('[T16 Benchmark] 100/1000/3000 sites:', JSON.stringify(results));
  });
});
