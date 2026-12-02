import type { SpatialLayoutItem, SpatialPlan } from './spatialCoordinates';

export type FiberRoutingMode = 'overhead' | 'underfloor';
export type FiberRouteResolution = 'tray_graph' | 'orthogonal_fallback';

export interface Point2DM {
  x_m: number;
  y_m: number;
}

export interface FiberRoutePoint3D {
  /** Centered Three.js X (m) */
  x: number;
  /** Floor-relative elevation Y (m) */
  y: number;
  /** Centered Three.js Z (m) */
  z: number;
}

export interface FiberHopBreakdown {
  fromLabel: string;
  toLabel: string;
  fromItemId: string;
  toItemId: string;
  resolution: FiberRouteResolution;
  trayElevationM: number;
  sourceHeightM: number;
  targetHeightM: number;
  verticalSourceM: number;
  verticalTargetM: number;
  inRackDressingM: number;
  horizontalRawM: number;
  horizontalWithMarginM: number;
  serviceLoopSlackM: number;
  exactLengthM: number;
  recommendedSkuM: number;
  path2D: Point2DM[];
  path3D: FiberRoutePoint3D[];
}

export interface FiberRouteResult {
  routingMode: FiberRoutingMode;
  resolution: FiberRouteResolution;
  hops: FiberHopBreakdown[];
  totalExactLengthM: number;
  totalRecommendedSkuM: number;
  traySegmentCount: number;
}

export interface FiberRouteOptions {
  sourceItemId: string;
  targetItemId: string;
  sourceU?: number;
  targetU?: number;
  odfItemId?: string | null;
  routingMode?: FiberRoutingMode;
  /** Custom overhead tray elevation if no tray item specifies z_m (default 2.4m) */
  overheadHeightM?: number;
  /** Custom underfloor tray elevation (default -0.4m) */
  underfloorHeightM?: number;
  /** Horizontal bend & routing margin ratio (default 0.08 = 8%) */
  horizontalMarginRatio?: number;
  /** Both-end service loop slack per hop in meters (default 1.0m) */
  serviceLoopSlackM?: number;
}

export const STANDARD_FIBER_SKUS_M = [1, 2, 3, 5, 7, 10, 15, 20, 25, 30, 40, 50] as const;

const U_HEIGHT_M = 0.04445;
const RACK_PLINTH_M = 0.15;
const TRAY_SNAP_TOLERANCE_M = 0.45;
const MAX_TRAY_ACCESS_DIST_M = 8.0;

function round2(v: number): number {
  return Math.round(v * 100) / 100;
}

function round3(v: number): number {
  return Math.round(v * 1000) / 1000;
}

export function uPositionToHeightM(uPosition: number | undefined, totalU = 42): number {
  const safeTotal = Math.max(1, Number.isFinite(totalU) ? totalU : 42);
  const defaultU = Math.ceil(safeTotal / 2);
  const u = uPosition != null && Number.isFinite(uPosition) ? Math.max(1, Math.min(safeTotal, uPosition)) : defaultU;
  return round3(RACK_PLINTH_M + (u - 0.5) * U_HEIGHT_M);
}

export function ceilToStandardFiberLength(exactMeters: number): number {
  if (!Number.isFinite(exactMeters) || exactMeters <= 0) return 1;
  for (const sku of STANDARD_FIBER_SKUS_M) {
    if (exactMeters <= sku) return sku;
  }
  return Math.ceil(exactMeters / 5) * 5;
}

interface TraySegment {
  id: string;
  p1: Point2DM;
  p2: Point2DM;
  z_m: number;
}

export function extractFiberTraySegments(items: SpatialLayoutItem[]): TraySegment[] {
  const segments: TraySegment[] = [];
  for (const item of items) {
    if (item.item_type !== 'fiber_tray') continue;
    const w = Math.max(0.05, Number(item.width_m) || 0.3);
    const d = Math.max(0.05, Number(item.depth_m) || 0.3);
    const baseRad = ((Number(item.rotation_deg) || 0) * Math.PI) / 180;
    const horizontalPrimary = w >= d;
    const halfLen = (horizontalPrimary ? w : d) / 2;
    const rad = horizontalPrimary ? baseRad : baseRad + Math.PI / 2;
    const dx = Math.cos(rad) * halfLen;
    const dy = Math.sin(rad) * halfLen;
    segments.push({
      id: item.id,
      p1: { x_m: item.x_m - dx, y_m: item.y_m - dy },
      p2: { x_m: item.x_m + dx, y_m: item.y_m + dy },
      z_m: Number.isFinite(item.z_m) ? item.z_m : 2.4,
    });
  }
  return segments;
}

function dist2D(a: Point2DM, b: Point2DM): number {
  return Math.hypot(a.x_m - b.x_m, a.y_m - b.y_m);
}

function projectPointToSegment(
  p: Point2DM,
  a: Point2DM,
  b: Point2DM,
): { point: Point2DM; t: number; dist: number } {
  const vx = b.x_m - a.x_m;
  const vy = b.y_m - a.y_m;
  const lenSq = vx * vx + vy * vy;
  if (lenSq < 1e-9) {
    return { point: { ...a }, t: 0, dist: dist2D(p, a) };
  }
  const rawT = ((p.x_m - a.x_m) * vx + (p.y_m - a.y_m) * vy) / lenSq;
  const t = Math.max(0, Math.min(1, rawT));
  const proj = { x_m: a.x_m + t * vx, y_m: a.y_m + t * vy };
  return { point: proj, t, dist: dist2D(p, proj) };
}

function segmentIntersection(
  a1: Point2DM,
  a2: Point2DM,
  b1: Point2DM,
  b2: Point2DM,
): { point: Point2DM; tA: number; tB: number } | null {
  const rX = a2.x_m - a1.x_m;
  const rY = a2.y_m - a1.y_m;
  const sX = b2.x_m - b1.x_m;
  const sY = b2.y_m - b1.y_m;
  const denom = rX * sY - rY * sX;
  if (Math.abs(denom) < 1e-9) return null;
  const qpX = b1.x_m - a1.x_m;
  const qpY = b1.y_m - a1.y_m;
  const tA = (qpX * sY - qpY * sX) / denom;
  const tB = (qpX * rY - qpY * rX) / denom;
  if (tA >= -1e-6 && tA <= 1 + 1e-6 && tB >= -1e-6 && tB <= 1 + 1e-6) {
    const clampedA = Math.max(0, Math.min(1, tA));
    const clampedB = Math.max(0, Math.min(1, tB));
    return {
      point: { x_m: a1.x_m + clampedA * rX, y_m: a1.y_m + clampedA * rY },
      tA: clampedA,
      tB: clampedB,
    };
  }
  return null;
}

interface GraphNode {
  id: number;
  point: Point2DM;
  z_m: number;
}

interface GraphEdge {
  to: number;
  weight: number;
}

function buildTrayGraphAndRoute(
  segments: TraySegment[],
  source: Point2DM,
  target: Point2DM,
): { path: Point2DM[]; avgZ: number } | null {
  if (segments.length === 0) return null;

  // Find closest access points on any tray segment for source & target
  let bestS: { segIdx: number; t: number; point: Point2DM; dist: number; z_m: number } | null = null;
  let bestT: { segIdx: number; t: number; point: Point2DM; dist: number; z_m: number } | null = null;

  segments.forEach((seg, idx) => {
    const ps = projectPointToSegment(source, seg.p1, seg.p2);
    if (!bestS || ps.dist < bestS.dist) {
      bestS = { segIdx: idx, t: ps.t, point: ps.point, dist: ps.dist, z_m: seg.z_m };
    }
    const pt = projectPointToSegment(target, seg.p1, seg.p2);
    if (!bestT || pt.dist < bestT.dist) {
      bestT = { segIdx: idx, t: pt.t, point: pt.point, dist: pt.dist, z_m: seg.z_m };
    }
  });

  if (!bestS || !bestT) return null;
  if (bestS.dist > MAX_TRAY_ACCESS_DIST_M || bestT.dist > MAX_TRAY_ACCESS_DIST_M) {
    return null;
  }

  // Collect split parameters t in [0, 1] per segment
  const splitsPerSeg: number[][] = segments.map(() => [0, 1]);
  splitsPerSeg[bestS.segIdx].push(bestS.t);
  splitsPerSeg[bestT.segIdx].push(bestT.t);

  const snapBridges: Array<{ segA: number; tA: number; segB: number; tB: number }> = [];

  for (let i = 0; i < segments.length; i++) {
    for (let j = i + 1; j < segments.length; j++) {
      const a = segments[i];
      const b = segments[j];
      const hit = segmentIntersection(a.p1, a.p2, b.p1, b.p2);
      if (hit) {
        splitsPerSeg[i].push(hit.tA);
        splitsPerSeg[j].push(hit.tB);
        snapBridges.push({ segA: i, tA: hit.tA, segB: j, tB: hit.tB });
        continue;
      }

      // T-junction / L-corner snap between endpoints and the opposite segment
      const checks: Array<{ segFrom: number; tFrom: number; pt: Point2DM; segTo: number }> = [
        { segFrom: i, tFrom: 0, pt: a.p1, segTo: j },
        { segFrom: i, tFrom: 1, pt: a.p2, segTo: j },
        { segFrom: j, tFrom: 0, pt: b.p1, segTo: i },
        { segFrom: j, tFrom: 1, pt: b.p2, segTo: i },
      ];
      for (const chk of checks) {
        const targetSeg = segments[chk.segTo];
        const proj = projectPointToSegment(chk.pt, targetSeg.p1, targetSeg.p2);
        if (proj.dist <= TRAY_SNAP_TOLERANCE_M) {
          splitsPerSeg[chk.segTo].push(proj.t);
          snapBridges.push({
            segA: chk.segFrom,
            tA: chk.tFrom,
            segB: chk.segTo,
            tB: proj.t,
          });
        }
      }
    }
  }

  const nodes: GraphNode[] = [];
  const adj: GraphEdge[][] = [];

  const addNode = (point: Point2DM, z_m: number): number => {
    for (let i = 0; i < nodes.length; i++) {
      if (dist2D(nodes[i].point, point) < 0.02 && Math.abs(nodes[i].z_m - z_m) < 0.05) {
        return i;
      }
    }
    const id = nodes.length;
    nodes.push({ id, point: { x_m: round3(point.x_m), y_m: round3(point.y_m) }, z_m });
    adj.push([]);
    return id;
  };

  const addUndirectedEdge = (u: number, v: number, weight: number) => {
    if (u === v) return;
    const w = Math.max(0.001, weight);
    adj[u].push({ to: v, weight: w });
    adj[v].push({ to: u, weight: w });
  };

  const segPointAt = (segIdx: number, t: number): Point2DM => {
    const s = segments[segIdx];
    return {
      x_m: s.p1.x_m + t * (s.p2.x_m - s.p1.x_m),
      y_m: s.p1.y_m + t * (s.p2.y_m - s.p1.y_m),
    };
  };

  // Create consecutive edges along every split segment
  for (let i = 0; i < segments.length; i++) {
    const sortedT = [...splitsPerSeg[i]].sort((x, y) => x - y);
    const dedupT: number[] = [];
    for (const t of sortedT) {
      if (dedupT.length === 0 || Math.abs(t - dedupT[dedupT.length - 1]) > 1e-4) {
        dedupT.push(t);
      }
    }
    let prevNodeId = addNode(segPointAt(i, dedupT[0]), segments[i].z_m);
    for (let k = 1; k < dedupT.length; k++) {
      const nextNodeId = addNode(segPointAt(i, dedupT[k]), segments[i].z_m);
      addUndirectedEdge(prevNodeId, nextNodeId, dist2D(nodes[prevNodeId].point, nodes[nextNodeId].point));
      prevNodeId = nextNodeId;
    }
  }

  // Connect snapped T/L/X intersections
  for (const br of snapBridges) {
    const u = addNode(segPointAt(br.segA, br.tA), segments[br.segA].z_m);
    const v = addNode(segPointAt(br.segB, br.tB), segments[br.segB].z_m);
    addUndirectedEdge(u, v, dist2D(nodes[u].point, nodes[v].point));
  }

  const startAccessId = addNode(bestS.point, bestS.z_m);
  const endAccessId = addNode(bestT.point, bestT.z_m);

  // Dijkstra shortest path
  const n = nodes.length;
  const dist = new Array<number>(n).fill(Infinity);
  const prev = new Array<number>(n).fill(-1);
  const visited = new Array<boolean>(n).fill(false);
  dist[startAccessId] = 0;

  for (let iter = 0; iter < n; iter++) {
    let u = -1;
    let bestD = Infinity;
    for (let i = 0; i < n; i++) {
      if (!visited[i] && dist[i] < bestD) {
        bestD = dist[i];
        u = i;
      }
    }
    if (u === -1 || u === endAccessId) break;
    visited[u] = true;
    for (const edge of adj[u]) {
      const nd = dist[u] + edge.weight;
      if (nd < dist[edge.to]) {
        dist[edge.to] = nd;
        prev[edge.to] = u;
      }
    }
  }

  if (!Number.isFinite(dist[endAccessId])) {
    return null;
  }

  // Reconstruct tray polyline
  const trayNodes: GraphNode[] = [];
  let cur = endAccessId;
  while (cur !== -1) {
    trayNodes.push(nodes[cur]);
    cur = prev[cur];
  }
  trayNodes.reverse();

  const fullPath: Point2DM[] = [];
  const pushPoint = (p: Point2DM) => {
    const rounded = { x_m: round3(p.x_m), y_m: round3(p.y_m) };
    if (fullPath.length === 0 || dist2D(fullPath[fullPath.length - 1], rounded) > 0.01) {
      fullPath.push(rounded);
    }
  };

  pushPoint(source);
  for (const gn of trayNodes) {
    pushPoint(gn.point);
  }
  pushPoint(target);

  const avgZ =
    trayNodes.reduce((acc, gn) => acc + gn.z_m, 0) / Math.max(1, trayNodes.length);

  return { path: fullPath, avgZ: round3(avgZ) };
}

function buildOrthogonalFallbackPath(source: Point2DM, target: Point2DM): Point2DM[] {
  const s = { x_m: round3(source.x_m), y_m: round3(source.y_m) };
  const t = { x_m: round3(target.x_m), y_m: round3(target.y_m) };
  if (Math.abs(s.x_m - t.x_m) < 0.02 || Math.abs(s.y_m - t.y_m) < 0.02) {
    return [s, t];
  }
  // Orthogonal L-turn (Manhattan)
  return [s, { x_m: t.x_m, y_m: s.y_m }, t];
}

function polylineLength2D(points: Point2DM[]): number {
  let total = 0;
  for (let i = 1; i < points.length; i++) {
    total += dist2D(points[i - 1], points[i]);
  }
  return total;
}

function toCentered3DPoint(
  p: Point2DM,
  yM: number,
  plan: Pick<SpatialPlan, 'width_m' | 'depth_m' | 'origin_x_m' | 'origin_y_m'>,
): FiberRoutePoint3D {
  const originX = Number.isFinite(plan.origin_x_m) ? plan.origin_x_m : 0;
  const originY = Number.isFinite(plan.origin_y_m) ? plan.origin_y_m : 0;
  const centerX = originX + (plan.width_m > 0 ? plan.width_m : 12) / 2;
  const centerZ = originY + (plan.depth_m > 0 ? plan.depth_m : 10) / 2;
  return {
    x: round3(p.x_m - centerX),
    y: round3(yM),
    z: round3(p.y_m - centerZ),
  };
}

function computeSingleHop(params: {
  fromItem: SpatialLayoutItem;
  toItem: SpatialLayoutItem;
  fromHeightM: number;
  toHeightM: number;
  traySegments: TraySegment[];
  plan: Pick<SpatialPlan, 'width_m' | 'depth_m' | 'origin_x_m' | 'origin_y_m'>;
  defaultTrayElevationM: number;
  horizontalMarginRatio: number;
  serviceLoopSlackM: number;
}): FiberHopBreakdown {
  const {
    fromItem,
    toItem,
    fromHeightM,
    toHeightM,
    traySegments,
    plan,
    defaultTrayElevationM,
    horizontalMarginRatio,
    serviceLoopSlackM,
  } = params;

  const sourcePt: Point2DM = { x_m: fromItem.x_m, y_m: fromItem.y_m };
  const targetPt: Point2DM = { x_m: toItem.x_m, y_m: toItem.y_m };

  const trayHit = buildTrayGraphAndRoute(traySegments, sourcePt, targetPt);
  const resolution: FiberRouteResolution = trayHit ? 'tray_graph' : 'orthogonal_fallback';
  const path2D = trayHit ? trayHit.path : buildOrthogonalFallbackPath(sourcePt, targetPt);
  const trayElevationM = trayHit ? trayHit.avgZ : defaultTrayElevationM;

  const verticalSourceM = round2(Math.abs(trayElevationM - fromHeightM));
  const verticalTargetM = round2(Math.abs(trayElevationM - toHeightM));
  // Each rack end consumes ~0.5m horizontal dressing; ODF end adds ~0.8m tray coiling
  const fromDressing = fromItem.item_type === 'odf' ? 0.8 : 0.5;
  const toDressing = toItem.item_type === 'odf' ? 0.8 : 0.5;
  const inRackDressingM = round2(fromDressing + toDressing);

  const horizontalRawM = round2(polylineLength2D(path2D));
  const horizontalWithMarginM = round2(horizontalRawM * (1 + horizontalMarginRatio));
  const slackM = round2(serviceLoopSlackM);

  const exactLengthM = round2(
    verticalSourceM + verticalTargetM + inRackDressingM + horizontalWithMarginM + slackM,
  );
  const recommendedSkuM = ceilToStandardFiberLength(exactLengthM);

  // Build 2.5D 3D path: source device U -> rise/drop to tray -> tray polyline -> drop/rise to target device U
  const path3D: FiberRoutePoint3D[] = [
    toCentered3DPoint(sourcePt, fromHeightM, plan),
    ...path2D.map(pt => toCentered3DPoint(pt, trayElevationM, plan)),
    toCentered3DPoint(targetPt, toHeightM, plan),
  ];

  return {
    fromLabel: fromItem.label || fromItem.id,
    toLabel: toItem.label || toItem.id,
    fromItemId: fromItem.id,
    toItemId: toItem.id,
    resolution,
    trayElevationM: round2(trayElevationM),
    sourceHeightM: round2(fromHeightM),
    targetHeightM: round2(toHeightM),
    verticalSourceM,
    verticalTargetM,
    inRackDressingM,
    horizontalRawM,
    horizontalWithMarginM,
    serviceLoopSlackM: slackM,
    exactLengthM,
    recommendedSkuM,
    path2D,
    path3D,
  };
}

/**
 * L2 Fiber Optic Cable Length & Routing Engine.
 * - Uses 2D `fiber_tray` segments (auto-splitting T/L/X junctions into a weighted graph) with Dijkstra shortest path.
 * - Automatically falls back to orthogonal Manhattan routing when no connected tray exists.
 * - Supports optional ODF intermediate hop (splits into 2 independent patch cords).
 */
export function computeFiberRoute(
  plan: Pick<SpatialPlan, 'width_m' | 'depth_m' | 'origin_x_m' | 'origin_y_m'>,
  items: SpatialLayoutItem[],
  options: FiberRouteOptions,
): FiberRouteResult | null {
  const sourceItem = items.find(i => i.id === options.sourceItemId);
  const targetItem = items.find(i => i.id === options.targetItemId);
  if (!sourceItem || !targetItem || sourceItem.id === targetItem.id) {
    return null;
  }

  const routingMode: FiberRoutingMode = options.routingMode ?? 'overhead';
  const defaultTrayElevationM =
    routingMode === 'underfloor'
      ? (options.underfloorHeightM ?? -0.4)
      : (options.overheadHeightM ?? 2.4);
  const horizontalMarginRatio = options.horizontalMarginRatio ?? 0.08;
  const serviceLoopSlackM = options.serviceLoopSlackM ?? 1.0;

  // Filter tray segments matching routing mode (overhead z >= 0, underfloor z < 0)
  const allTrays = extractFiberTraySegments(items);
  const modeTrays = allTrays.filter(seg =>
    routingMode === 'underfloor' ? seg.z_m < 0 : seg.z_m >= 0,
  );
  const activeTrays = modeTrays.length > 0 ? modeTrays : allTrays;

  const sourceH = uPositionToHeightM(options.sourceU);
  const targetH = uPositionToHeightM(options.targetU);

  const odfItem =
    options.odfItemId &&
    options.odfItemId !== sourceItem.id &&
    options.odfItemId !== targetItem.id
      ? items.find(i => i.id === options.odfItemId)
      : undefined;

  const hops: FiberHopBreakdown[] = [];
  if (odfItem) {
    const odfH = 1.25; // Typical ODF mid-frame splice/patch shelf height
    hops.push(
      computeSingleHop({
        fromItem: sourceItem,
        toItem: odfItem,
        fromHeightM: sourceH,
        toHeightM: odfH,
        traySegments: activeTrays,
        plan,
        defaultTrayElevationM,
        horizontalMarginRatio,
        serviceLoopSlackM,
      }),
    );
    hops.push(
      computeSingleHop({
        fromItem: odfItem,
        toItem: targetItem,
        fromHeightM: odfH,
        toHeightM: targetH,
        traySegments: activeTrays,
        plan,
        defaultTrayElevationM,
        horizontalMarginRatio,
        serviceLoopSlackM,
      }),
    );
  } else {
    hops.push(
      computeSingleHop({
        fromItem: sourceItem,
        toItem: targetItem,
        fromHeightM: sourceH,
        toHeightM: targetH,
        traySegments: activeTrays,
        plan,
        defaultTrayElevationM,
        horizontalMarginRatio,
        serviceLoopSlackM,
      }),
    );
  }

  const allViaTray = hops.every(h => h.resolution === 'tray_graph');
  return {
    routingMode,
    resolution: allViaTray ? 'tray_graph' : 'orthogonal_fallback',
    hops,
    totalExactLengthM: round2(hops.reduce((sum, h) => sum + h.exactLengthM, 0)),
    totalRecommendedSkuM: hops.reduce((sum, h) => sum + h.recommendedSkuM, 0),
    traySegmentCount: activeTrays.length,
  };
}
