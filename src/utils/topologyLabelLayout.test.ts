import { describe, expect, it } from 'vitest';
import {
  estimateTopologyTextWidth,
  fitTopologyLabelText,
  wrapTopologyLabelLines,
  topologyLabelSpacing,
  resolveTopologyDeviceLabelPlacements,
  resolveTopologyDeviceLabelPlacementsLocal,
  resolveTopologyPortLabelPlacements,
  type TopologyLabelRect,
  type TopologyDeviceLabelCandidate,
  type TopologyPortLabelCandidate,
} from './topologyLabelLayout';

const rectFor = (point: { x: number; y: number }, width: number, height: number): TopologyLabelRect => ({ ...point, width, height, });

const boxesOverlapWithGap = (
  left: TopologyLabelRect,
  right: TopologyLabelRect,
  gap: number,
) => (
  Math.abs(left.x - right.x) * 2 < left.width + right.width + gap * 2
  && Math.abs(left.y - right.y) * 2 < left.height + right.height + gap * 2
);

describe('topology device label collision layout', () => {
  it('keeps default positions when labels do not collide', () => {
    const candidates: TopologyDeviceLabelCandidate[] = [ { id: 'switch-2', x: 260, y: 140, width: 92, height: 20 }, { id: 'switch-1', x: 120, y: 140, width: 88, height: 20 }, ];
    expect(resolveTopologyDeviceLabelPlacements(candidates, [])).toEqual({ 'switch-1': { x: 120, y: 140 }, 'switch-2': { x: 260, y: 140 }, });
  });
  it('moves stacked names below glyphs and separates manual overlaps deterministically', () => {
    const candidates: TopologyDeviceLabelCandidate[] = [
      { id: 'device-3', x: 100, y: 100, width: 70, height: 22 },
      { id: 'device-2', x: 100, y: 100, width: 84, height: 26 },
      { id: 'device-1', x: 100, y: 100, width: 76, height: 18 },
    ];
    const glyphs = [100, 170, 240].map((y) => rectFor({ x: 100, y }, 76, 50));
    const placements = resolveTopologyDeviceLabelPlacements(candidates, glyphs, 4);
    const reversedPlacements = resolveTopologyDeviceLabelPlacements([...candidates].reverse(), glyphs, 4);
    expect(placements).toEqual(reversedPlacements);
    expect(placements['device-1'].y).toBeGreaterThan(265);
    expect(placements['device-2'].y).toBeGreaterThan(placements['device-1'].y);
    expect(placements['device-3'].y).toBeGreaterThan(placements['device-2'].y);
    expect(Object.values(placements).every((point) => point.x === 100)).toBe(true);
    const labels = candidates.map((candidate) => ({ ...placements[candidate.id], width: candidate.width, height: candidate.height, }));
    labels.forEach((label) => { expect(glyphs.some((glyph) => boxesOverlapWithGap(label, glyph, 4))).toBe(false); });
    labels.forEach((label, index) => { expect(labels.slice(index + 1).some((other) => boxesOverlapWithGap(label, other, 4))).toBe(false); });
  });
});

describe('topology port label collision layout', () => {
  it('moves labels away from a device-name obstacle and keeps the boxes separate', () => {
    const candidates: TopologyPortLabelCandidate[] = [
      { id: 'link-a:source', x: 120, y: 120, width: 70, height: 12, normal: { x: 0, y: 1 }, tangent: { x: 1, y: 0 } },
      { id: 'link-b:source', x: 120, y: 120, width: 70, height: 12, normal: { x: 0, y: 1 }, tangent: { x: 1, y: 0 } },
    ];
    const placements = resolveTopologyPortLabelPlacements(
      candidates,
      [rectFor({ x: 120, y: 120 }, 58, 42)],
      { gap: 4, bounds: { minX: 20, maxX: 220, minY: 20, maxY: 220 }, hideOnCollision: true },
    );
    expect(placements['link-a:source'].hidden).toBe(false);
    expect(placements['link-b:source'].hidden).toBe(false);
    expect(placements['link-a:source']).not.toEqual({ x: 120, y: 120, hidden: false });
    const first = placements['link-a:source'];
    const second = placements['link-b:source'];
    const separated = Math.abs(first.x - second.x) * 2 >= 70 + 70 || Math.abs(first.y - second.y) * 2 >= 12 + 12;
    expect(separated).toBe(true);
  });
  it('keeps selected labels visible when dense space forces a residual collision', () => {
    const placements = resolveTopologyPortLabelPlacements(
      [{ id: 'selected', x: 50, y: 50, width: 90, height: 18, priority: 200 }, { id: 'secondary', x: 50, y: 50, width: 90, height: 18 },],
      [rectFor({ x: 50, y: 50 }, 160, 160)],
      { gap: 4, bounds: { minX: 50, maxX: 50, minY: 50, maxY: 50 }, hideOnCollision: true },
    );
    expect(placements.selected.hidden).toBe(false);
    expect(placements.secondary.hidden).toBe(true);
  });
});



it('matches exact positive horizontal spacing at shared X, fractional rows and the 4px boundary', () => {
  const points = Array.from({ length: 213 }, (_, i) => ({
    id: String(i), x: (i * 17) % 43 - 20, y: (i * 29) % 81 / 2 - 17,
  }));
  points.push({ id: 'isolated', x: 1, y: 100 });
  const spacing = topologyLabelSpacing(points);
  for (const p of points) {
    const distances = points.filter(q => Math.abs(q.y - p.y) <= 4 && q.x !== p.x).map(q => Math.abs(q.x - p.x));
    expect(spacing.get(p.id)).toBe(distances.length ? Math.min(...distances) : undefined);
  }
});

describe('100-seed label spacing, collision, and local incremental parity', () => {
  const mulberry32 = (seed: number) => {
    let a = seed >>> 0;
    return () => {
      a = (a + 0x6d2b79f5) >>> 0;
      let t = Math.imul(a ^ (a >>> 15), 1 | a);
      t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
      return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
    };
  };

  it('matches naive O(N^2) spacing across 100 seeds including flat rows, overlapping Y bands, same-X, and ±4px boundaries', () => {
    for (let seed = 0; seed < 100; seed += 1) {
      const rng = mulberry32(seed + 7001);
      const count = 10 + Math.floor(rng() * 60);
      const points: Array<{ id: string; x: number; y: number }> = [];
      const flatRows = seed % 2 === 0;
      for (let i = 0; i < count; i += 1) {
        const x = Math.round((rng() * 120 - 60) * 2) / 2;
        const y = flatRows
          ? Math.floor(rng() * 6) * 125 + (rng() < 0.25 ? (Math.floor(rng() * 9) - 4) * 0.5 : 0)
          : Math.round((rng() * 40 - 20) * 2) / 2;
        points.push({ id: `p-${i}`, x, y });
      }
      // Deliberate same-X, exact 4px, and 4.5px boundary neighbors.
      if (points.length >= 4) {
        points[1].x = points[0].x;
        points[1].y = points[0].y + 2;
        points[2].x = points[0].x + 13.5;
        points[2].y = points[0].y + 4;
        points[3].x = points[0].x + 7.5;
        points[3].y = points[0].y + 4.5;
      }
      const spacing = topologyLabelSpacing(points);
      for (const p of points) {
        const distances = points
          .filter((q) => Math.abs(q.y - p.y) <= 4 && q.x !== p.x)
          .map((q) => Math.abs(q.x - p.x));
        expect(spacing.get(p.id)).toBe(distances.length ? Math.min(...distances) : undefined);
      }
    }
  });

  it('matches exact naive top-to-bottom device label placement and bit-exact local incremental updates across 100 seeds', () => {
    const collator = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });
    const naiveDeviceLabels = (
      cands: TopologyDeviceLabelCandidate[],
      glyphs: TopologyLabelRect[],
      gap: number,
    ): Record<string, { x: number; y: number }> => {
      const ordered = cands
        .filter((c) => c.id && Number.isFinite(c.x) && Number.isFinite(c.y))
        .map((c) => ({ ...c, width: Math.max(1, c.width), height: Math.max(1, c.height) }))
        .sort((a, b) => a.y - b.y || collator.compare(a.id, b.id));
      const obstacles: TopologyLabelRect[] = [...glyphs];
      const out: Record<string, { x: number; y: number }> = {};
      for (const c of ordered) {
        let y = c.y;
        for (let attempt = 0; attempt <= obstacles.length; attempt += 1) {
          let nextY = -Infinity;
          let hit = false;
          for (const o of obstacles) {
            if (
              Math.abs(c.x - o.x) * 2 < c.width + gap * 2 + o.width
              && Math.abs(y - o.y) * 2 < c.height + gap * 2 + o.height
            ) {
              hit = true;
              nextY = Math.max(nextY, o.y + Math.max(1, o.height) / 2 + gap + c.height / 2);
            }
          }
          if (!hit || nextY === y) break;
          y = nextY;
        }
        out[c.id] = { x: c.x, y };
        obstacles.push({ x: c.x, y, width: c.width, height: c.height });
      }
      return out;
    };

    let localPathHitCount = 0;
    for (let seed = 0; seed < 100; seed += 1) {
      const rng = mulberry32(seed + 9001);
      // Use 72..120 nodes so the local incremental solver exercises its fast local path (>64 nodes).
      const count = 72 + Math.floor(rng() * 48);
      const cols = 8;
      const gap = 3 + (seed % 4);
      const glyphs: TopologyLabelRect[] = [];
      const candidates: TopologyDeviceLabelCandidate[] = [];
      for (let i = 0; i < count; i += 1) {
        const col = i % cols;
        const row = Math.floor(i / cols);
        const x = col * 110 + Math.round((rng() - 0.5) * 40);
        const y = row * 120 + Math.round((rng() - 0.5) * 30);
        glyphs.push({ x, y, width: 52, height: 52 });
        candidates.push({
          id: `sw-${i}`,
          x,
          y: y + (rng() < 0.2 ? 8 : 39),
          width: 60 + Math.floor(rng() * 44),
          height: rng() < 0.25 ? 30 : 20,
        });
      }

      const solved = resolveTopologyDeviceLabelPlacements(candidates, glyphs, gap);
      const reversed = resolveTopologyDeviceLabelPlacements([...candidates].reverse(), glyphs, gap);
      expect(reversed).toEqual(solved);

      // First 25 seeds also verify against naive O(N^2) reference solver.
      if (seed < 25) {
        expect(solved).toEqual(naiveDeviceLabels(candidates, glyphs, gap));
      }

      // Simulate dragging 1 or 2 nodes onto another node's neighborhood (colliding drag).
      const moveCount = seed % 5 === 0 ? 2 : 1;
      const movedGlyphs = glyphs.map((g) => ({ ...g }));
      const movedCands = candidates.map((c) => ({ ...c }));
      const dirtyRegions: TopologyLabelRect[] = [];
      for (let m = 0; m < moveCount; m += 1) {
        const srcIdx = Math.floor(rng() * count);
        const dstIdx = (srcIdx + 1 + Math.floor(rng() * (count - 1))) % count;
        const oldGlyph = glyphs[srcIdx];
        const oldCand = candidates[srcIdx];
        const oldPlaced = solved[oldCand.id];
        const newX = glyphs[dstIdx].x + Math.round((rng() - 0.5) * 24);
        const newY = glyphs[dstIdx].y + Math.round((rng() - 0.5) * 24);
        const newCandY = newY + (oldCand.y - oldGlyph.y);
        movedGlyphs[srcIdx] = { ...oldGlyph, x: newX, y: newY };
        movedCands[srcIdx] = { ...oldCand, x: newX, y: newCandY };
        dirtyRegions.push(
          oldGlyph,
          { x: oldPlaced.x, y: oldPlaced.y, width: oldCand.width, height: oldCand.height },
          movedGlyphs[srcIdx],
          { x: newX, y: newCandY, width: oldCand.width, height: oldCand.height },
        );
      }

      const expectedAfterDrag = resolveTopologyDeviceLabelPlacements(movedCands, movedGlyphs, gap);
      const localRes = resolveTopologyDeviceLabelPlacementsLocal(movedCands, movedGlyphs, solved, dirtyRegions, gap);
      if (localRes.usedLocalPath) localPathHitCount += 1;
      const merged = localRes.usedLocalPath ? { ...solved, ...localRes.updated } : localRes.updated;
      expect(merged).toEqual(expectedAfterDrag);
    }
    expect(localPathHitCount).toBeGreaterThan(80);
  });

  it('produces deterministic port label placements independent of input order across 100 seeds', () => {
    for (let seed = 0; seed < 100; seed += 1) {
      const rng = mulberry32(seed + 11001);
      const obstacles: TopologyLabelRect[] = Array.from({ length: 12 }, () => ({
        x: Math.round(rng() * 300),
        y: Math.round(rng() * 220),
        width: 52,
        height: 44,
      }));
      const candidates: TopologyPortLabelCandidate[] = Array.from({ length: 14 }, (_, i) => ({
        id: `port-${i}`,
        x: Math.round(rng() * 300),
        y: Math.round(rng() * 220),
        width: 44 + (i % 4) * 10,
        height: 14,
        normal: { x: i % 2 === 0 ? 0 : 1, y: i % 2 === 0 ? 1 : 0 },
        tangent: { x: 1, y: (i % 3) - 1 },
        priority: i === 0 ? 200 : i % 5,
      }));
      const opts = { gap: 4, bounds: { minX: 0, maxX: 340, minY: 0, maxY: 260 }, hideOnCollision: true };
      const placed = resolveTopologyPortLabelPlacements(candidates, obstacles, opts);
      const reversed = resolveTopologyPortLabelPlacements([...candidates].reverse(), obstacles, opts);
      expect(reversed).toEqual(placed);
    }
  });

  it('estimates bold uppercase ASCII and CJK widths accurately, wraps on -/._, and caps line count with ellipsis', () => {
    // Bold uppercase ASCII must not underestimate at 5.8px/char
    const upperW = estimateTopologyTextWidth('CORE-SWITCH-01', true);
    expect(upperW).toBeGreaterThan(14 * 7);
    const cjkW = estimateTopologyTextWidth('武汉核心机房汇聚层', true);
    expect(cjkW).toBeGreaterThan(9 * 11.5);

    // Wraps cleanly on '_', '.', '-' and caps at maxLines=3 with ellipsis so role bands don't overflow
    const veryLong = 'WH_DC02.CORE_DISTRIBUTION.ACCESS_FLOOR09.RACK_A12_SWITCH_UNIT_99999';
    const lines = wrapTopologyLabelLines(veryLong, 120, { maxLines: 3, boldUppercase: true });
    expect(lines).toHaveLength(3);
    expect(lines[2].endsWith('...')).toBe(true);
    for (const line of lines) {
      expect(estimateTopologyTextWidth(line, true)).toBeLessThanOrEqual(120.01);
    }

    // Width-aware truncation replaces hardcoded 18/12 char slicing
    const wideSite = 'WH-DC-02-PRODUCTION-CAMPUS-NORTH-BUILDING';
    expect(fitTopologyLabelText(wideSite, 400, false)).toBe(wideSite);
    const narrowFit = fitTopologyLabelText('武汉核心生产数据中心一期二号机房', 110, false);
    expect(narrowFit.endsWith('...')).toBe(true);
    expect(estimateTopologyTextWidth(narrowFit, false)).toBeLessThanOrEqual(110.01);
  });

  it('enforces single gap (not 2*gap) between port labels and fans zero-length edge vectors cleanly', () => {
    // Two 40x12 port labels separated by y=18 (edge-to-edge gap = 6 >= gap=4, but < 2*gap=8).
    // With the PR04-10 fix, neither label should collide or move.
    const pair: TopologyPortLabelCandidate[] = [
      { id: 'p-1', x: 100, y: 100, width: 40, height: 12 },
      { id: 'p-2', x: 100, y: 118, width: 40, height: 12 },
    ];
    const pairPlaced = resolveTopologyPortLabelPlacements(pair, [], { gap: 4, hideOnCollision: true });
    expect(pairPlaced['p-1']).toEqual({ x: 100, y: 100, hidden: false });
    expect(pairPlaced['p-2']).toEqual({ x: 100, y: 118, hidden: false });

    // Zero-length edge passing {0, 0} normal & tangent vectors must fan apart instead of collapsing
    const zeroLenCands: TopologyPortLabelCandidate[] = [
      { id: 'z-1', x: 120, y: 120, width: 40, height: 12, normal: { x: 0, y: 0 }, tangent: { x: 0, y: 0 } },
      { id: 'z-2', x: 120, y: 120, width: 40, height: 12, normal: { x: 0, y: 0 }, tangent: { x: 0, y: 0 } },
    ];
    const zeroPlaced = resolveTopologyPortLabelPlacements(zeroLenCands, [], { gap: 4, hideOnCollision: true });
    expect(zeroPlaced['z-1'].hidden).toBe(false);
    expect(zeroPlaced['z-2'].hidden).toBe(false);
    const dx = Math.abs(zeroPlaced['z-1'].x - zeroPlaced['z-2'].x);
    const dy = Math.abs(zeroPlaced['z-1'].y - zeroPlaced['z-2'].y);
    expect(dx >= 44 || dy >= 16).toBe(true);
  });
});
