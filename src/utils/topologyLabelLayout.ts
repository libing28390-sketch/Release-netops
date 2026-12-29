export type TopologyLabelPoint = {x: number; y: number;};

export type TopologyLabelRect = TopologyLabelPoint & {width: number; height: number;};

export type TopologyPortLabelCandidate = TopologyLabelPoint & {
  id: string;
  width: number;
  height: number;
  /** Perpendicular direction used to fan labels away from a link. */
  normal?: TopologyLabelPoint;
  /** Direction pointing away from the endpoint toward the remote endpoint. */
  tangent?: TopologyLabelPoint;
  priority?: number;
};

export type TopologyPortLabelPlacement = TopologyLabelPoint & {hidden: boolean;};

export type TopologyLabelLayoutBounds = {minX: number; maxX: number; minY: number; maxY: number;};

export type TopologyLabelLayoutOptions = {bounds?: TopologyLabelLayoutBounds; gap?: number; hideOnCollision?: boolean;};

const DEFAULT_GAP = 5;
const DENSE_GRID_MAX_CELLS = 262144;
const LABEL_PUSH_EPSILON = 1e-6;
const PORT_FAN_DISTANCES = [14, 28, 44, 64, 88] as const;

const isWideCodePoint = (cp: number): boolean => (
  (cp >= 0x2e80 && cp <= 0x9fff)
  || (cp >= 0xf900 && cp <= 0xfaff)
  || (cp >= 0xff00 && cp <= 0xffef)
);

/**
 * Estimate rendered label text width in CSS pixels.
 * `boldUppercase` (default `false`) switches to bold 12.5px uppercase metrics
 * (~7.8px ASCII, 12.5px CJK) so long uppercase hostnames wrap accurately rather
 * than underestimating width by ~35–45%.
 */
export const estimateTopologyTextWidth = (value: string, boldUppercase = false): number => {
  const text = String(value || '');
  const wideW = boldUppercase ? 12.5 : 11.5;
  const narrowW = boldUppercase ? 7.8 : 6.4;
  let width = 0;
  for (let i = 0; i < text.length;) {
    const cp = text.codePointAt(i)!;
    width += isWideCodePoint(cp) ? wideW : narrowW;
    i += cp > 0xffff ? 2 : 1;
  }
  return width;
};

/**
 * Truncate a single-line label to fit within `maxWidth` using width-aware
 * CJK/ASCII metrics (instead of fixed character-count slicing).
 */
export const fitTopologyLabelText = (label: string, maxWidth: number, boldUppercase = false): string => {
  const text = String(label || '');
  if (!text || estimateTopologyTextWidth(text, boldUppercase) <= maxWidth) return text;
  const ellipsisW = estimateTopologyTextWidth('...', boldUppercase);
  let width = 0;
  let end = 0;
  const wideW = boldUppercase ? 12.5 : 11.5;
  const narrowW = boldUppercase ? 7.8 : 6.4;
  for (let i = 0; i < text.length;) {
    const cp = text.codePointAt(i)!;
    const step = cp > 0xffff ? 2 : 1;
    const chW = isWideCodePoint(cp) ? wideW : narrowW;
    if (width + chW + ellipsisW > maxWidth) break;
    width += chW;
    end = i + step;
    i += step;
  }
  if (end === 0) {
    const firstCp = text.codePointAt(0)!;
    end = firstCp > 0xffff ? 2 : 1;
  }
  return `${text.slice(0, end)}...`;
};

export type WrapTopologyLabelOptions = {
  /** Maximum wrapped lines before ellipsizing the final line (default 3; pass Infinity for unbounded). */
  maxLines?: number;
  /** Use bold uppercase 12.5px metrics (default true for device hostnames). */
  boldUppercase?: boolean;
};

const findWrapBreakIndex = (line: string): number => {
  const minPos = Math.ceil(line.length * 0.55);
  let best = -1;
  for (let i = line.length - 1; i >= minPos; i -= 1) {
    const ch = line.charCodeAt(i);
    // '-', '_', '.'
    if (ch === 45 || ch === 95 || ch === 46) {
      best = i;
      break;
    }
  }
  return best;
};

/**
 * Wrap a device or site label across multiple lines with accurate CJK/bold
 * uppercase width estimation, breaking cleanly on `-`, `_`, or `.`, and
 * capping line count with ellipsis so ultra-long hostnames never overflow role
 * band vertical bounds.
 */
export const wrapTopologyLabelLines = (
  label: string,
  maxWidth: number,
  options: WrapTopologyLabelOptions = {},
): string[] => {
  const text = String(label || '');
  if (!text) return [];
  const boldUppercase = options.boldUppercase ?? true;
  const maxLines = options.maxLines === undefined ? 3 : Math.max(1, Math.floor(options.maxLines));
  const lines: string[] = [];
  let line = '';
  for (let i = 0; i < text.length;) {
    const cp = text.codePointAt(i)!;
    const step = cp > 0xffff ? 2 : 1;
    const ch = text.slice(i, i + step);
    if (line && estimateTopologyTextWidth(line + ch, boldUppercase) > maxWidth) {
      if (lines.length + 1 >= maxLines) {
        const remainder = line + text.slice(i);
        lines.push(fitTopologyLabelText(remainder, maxWidth, boldUppercase));
        return lines;
      }
      const sepIdx = findWrapBreakIndex(line);
      if (sepIdx >= 0) {
        lines.push(line.slice(0, sepIdx + 1));
        line = line.slice(sepIdx + 1);
      } else {
        lines.push(line);
        line = '';
      }
    }
    line += ch;
    i += step;
  }
  if (line) lines.push(line);
  return lines;
};

const finite = (value: unknown, fallback: number) => {
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : fallback;
};

const normalize = (vector: TopologyLabelPoint): TopologyLabelPoint => {
  const length = Math.hypot(vector.x, vector.y);
  return length > 0.0001 ? { x: vector.x / length, y: vector.y / length } : { x: 0, y: 0 };
};

const safeHalfExtent = (value: number): number => {
  const parsed = Number(value);
  return (Number.isFinite(parsed) && parsed > 1 ? parsed : 1) / 2;
};

type SpatialGrid = {
  add: (x: number, y: number, width: number, height: number) => void;
  countXY: (x: number, y: number, expandedW: number, expandedH: number) => number;
  resolvePushY: (x: number, y: number, expandedW: number, expandedH: number, labelGap: number, halfCandidateH: number) => number;
};

// One entry per rectangle, indexed by its centre. Cell dimensions grow
// to cover the widest/tallest indexed rectangle, so adjacent cells suffice.
// Uses a zero-allocation dense Int32Array linked-list grid whenever the
// occupied cell span fits comfortably in L2 cache, falling back to a nested
// SMI Map for extreme/sparse coordinate spans.
const createSpatialGrid = (
  obstacles: TopologyLabelRect[],
  candidates: TopologyLabelRect[],
  gap: number,
  extraCapacity = candidates.length,
): SpatialGrid => {
  let cellW = 1;
  let cellH = 1;
  for (let i = 0; i < obstacles.length; i += 1) {
    const rect = obstacles[i];
    const w = finite(rect.width, 1);
    const h = finite(rect.height, 1);
    if (w > cellW) cellW = w;
    if (h > cellH) cellH = h;
  }
  for (let i = 0; i < candidates.length; i += 1) {
    const rect = candidates[i];
    const w = finite(rect.width, 1);
    const h = finite(rect.height, 1);
    if (w > cellW) cellW = w;
    if (h > cellH) cellH = h;
  }
  cellW += 2 * gap;
  cellH += 2 * gap;

  let minCx = Number.POSITIVE_INFINITY;
  let maxCx = Number.NEGATIVE_INFINITY;
  let minCy = Number.POSITIVE_INFINITY;
  let maxCy = Number.NEGATIVE_INFINITY;
  for (let i = 0; i < obstacles.length; i += 1) {
    const cx = Math.floor(obstacles[i].x / cellW);
    const cy = Math.floor(obstacles[i].y / cellH);
    if (cx < minCx) minCx = cx;
    if (cx > maxCx) maxCx = cx;
    if (cy < minCy) minCy = cy;
    if (cy > maxCy) maxCy = cy;
  }
  for (let i = 0; i < candidates.length; i += 1) {
    const cx = Math.floor(candidates[i].x / cellW);
    const cy = Math.floor(candidates[i].y / cellH);
    if (cx < minCx) minCx = cx;
    if (cx > maxCx) maxCx = cx;
    if (cy < minCy) minCy = cy;
    if (cy > maxCy) maxCy = cy;
  }

  const hasBounds = Number.isFinite(minCx) && Number.isFinite(minCy);
  const cols = hasBounds ? maxCx - minCx + 3 : 0;
  const rowsCount = hasBounds ? maxCy - minCy + 11 : 0; // +1 top pad, +9 bottom push headroom

  if (hasBounds && cols > 0 && rowsCount > 0 && cols * rowsCount <= DENSE_GRID_MAX_CELLS) {
    const ox = 1 - minCx;
    const oy = 1 - minCy;
    const maxCol = cols - 2;
    const maxRow = rowsCount - 2;
    const head = new Int32Array(cols * rowsCount);
    head.fill(-1);
    const capacity = Math.max(1, obstacles.length + extraCapacity);
    let next = new Int32Array(capacity);
    let ix = new Float64Array(capacity);
    let iy = new Float64Array(capacity);
    let iw = new Float64Array(capacity);
    let ih = new Float64Array(capacity);
    let ish = new Float64Array(capacity);
    let count = 0;
    let overflowRows: Map<number, Map<number, number[]>> | null = null;

    const ensureCapacity = () => {
      if (count < ix.length) return;
      const newCap = ix.length * 2;
      const nextNew = new Int32Array(newCap); nextNew.set(next); next = nextNew;
      const ixNew = new Float64Array(newCap); ixNew.set(ix); ix = ixNew;
      const iyNew = new Float64Array(newCap); iyNew.set(iy); iy = iyNew;
      const iwNew = new Float64Array(newCap); iwNew.set(iw); iw = iwNew;
      const ihNew = new Float64Array(newCap); ihNew.set(ih); ih = ihNew;
      const ishNew = new Float64Array(newCap); ishNew.set(ish); ish = ishNew;
    };

    const add = (x: number, y: number, width: number, height: number) => {
      ensureCapacity();
      const id = count++;
      ix[id] = x;
      iy[id] = y;
      iw[id] = width;
      ih[id] = height;
      ish[id] = safeHalfExtent(height);
      const col = Math.floor(x / cellW) + ox;
      const row = Math.floor(y / cellH) + oy;
      if (col >= 1 && col <= maxCol && row >= 1 && row <= maxRow) {
        const slot = row * cols + col;
        next[id] = head[slot];
        head[slot] = id;
      } else {
        if (!overflowRows) overflowRows = new Map();
        let ovRow = overflowRows.get(row);
        if (!ovRow) { ovRow = new Map(); overflowRows.set(row, ovRow); }
        let ovCell = ovRow.get(col);
        if (ovCell) ovCell.push(id);
        else ovRow.set(col, [id]);
      }
    };

    for (let i = 0; i < obstacles.length; i += 1) {
      const o = obstacles[i];
      add(o.x, o.y, o.width, o.height);
    }

    const countXY = (x: number, y: number, expandedW: number, expandedH: number): number => {
      const col = Math.floor(x / cellW) + ox;
      const row = Math.floor(y / cellH) + oy;
      let hits = 0;
      if (col >= 1 && col <= maxCol && row >= 1 && row <= maxRow) {
        for (let dy = -1; dy <= 1; dy += 1) {
          const rb = (row + dy) * cols + col;
          for (let dx = -1; dx <= 1; dx += 1) {
            for (let id = head[rb + dx]; id !== -1; id = next[id]) {
              if (
                Math.abs(x - ix[id]) * 2 < expandedW + iw[id]
                && Math.abs(y - iy[id]) * 2 < expandedH + ih[id]
              ) {
                hits += 1;
              }
            }
          }
        }
      } else {
        for (let dy = -1; dy <= 1; dy += 1) {
          const r = row + dy;
          if (r >= 0 && r < rowsCount) {
            const rb = r * cols;
            for (let dx = -1; dx <= 1; dx += 1) {
              const c = col + dx;
              if (c >= 0 && c < cols) {
                for (let id = head[rb + c]; id !== -1; id = next[id]) {
                  if (
                    Math.abs(x - ix[id]) * 2 < expandedW + iw[id]
                    && Math.abs(y - iy[id]) * 2 < expandedH + ih[id]
                  ) {
                    hits += 1;
                  }
                }
              }
            }
          }
        }
      }
      if (overflowRows) {
        for (let dy = -1; dy <= 1; dy += 1) {
          const ovRow = overflowRows.get(row + dy);
          if (!ovRow) continue;
          for (let dx = -1; dx <= 1; dx += 1) {
            const ovCell = ovRow.get(col + dx);
            if (!ovCell) continue;
            for (let k = 0; k < ovCell.length; k += 1) {
              const id = ovCell[k];
              if (
                Math.abs(x - ix[id]) * 2 < expandedW + iw[id]
                && Math.abs(y - iy[id]) * 2 < expandedH + ih[id]
              ) {
                hits += 1;
              }
            }
          }
        }
      }
      return hits;
    };

    const resolvePushY = (
      x: number,
      y: number,
      expandedW: number,
      expandedH: number,
      labelGap: number,
      halfCandidateH: number,
    ): number => {
      const col = Math.floor(x / cellW) + ox;
      const row = Math.floor(y / cellH) + oy;
      let nextY = Number.NEGATIVE_INFINITY;
      if (col >= 1 && col <= maxCol && row >= 1 && row <= maxRow) {
        for (let dy = -1; dy <= 1; dy += 1) {
          const rb = (row + dy) * cols + col;
          for (let dx = -1; dx <= 1; dx += 1) {
            for (let id = head[rb + dx]; id !== -1; id = next[id]) {
              if (
                Math.abs(x - ix[id]) * 2 < expandedW + iw[id]
                && Math.abs(y - iy[id]) * 2 < expandedH + ih[id]
              ) {
                const candidateY = iy[id] + ish[id] + labelGap + halfCandidateH;
                if (candidateY > nextY) nextY = candidateY;
              }
            }
          }
        }
      } else {
        for (let dy = -1; dy <= 1; dy += 1) {
          const r = row + dy;
          if (r >= 0 && r < rowsCount) {
            const rb = r * cols;
            for (let dx = -1; dx <= 1; dx += 1) {
              const c = col + dx;
              if (c >= 0 && c < cols) {
                for (let id = head[rb + c]; id !== -1; id = next[id]) {
                  if (
                    Math.abs(x - ix[id]) * 2 < expandedW + iw[id]
                    && Math.abs(y - iy[id]) * 2 < expandedH + ih[id]
                  ) {
                    const candidateY = iy[id] + ish[id] + labelGap + halfCandidateH;
                    if (candidateY > nextY) nextY = candidateY;
                  }
                }
              }
            }
          }
        }
      }
      if (overflowRows) {
        for (let dy = -1; dy <= 1; dy += 1) {
          const ovRow = overflowRows.get(row + dy);
          if (!ovRow) continue;
          for (let dx = -1; dx <= 1; dx += 1) {
            const ovCell = ovRow.get(col + dx);
            if (!ovCell) continue;
            for (let k = 0; k < ovCell.length; k += 1) {
              const id = ovCell[k];
              if (
                Math.abs(x - ix[id]) * 2 < expandedW + iw[id]
                && Math.abs(y - iy[id]) * 2 < expandedH + ih[id]
              ) {
                const candidateY = iy[id] + ish[id] + labelGap + halfCandidateH;
                if (candidateY > nextY) nextY = candidateY;
              }
            }
          }
        }
      }
      return nextY;
    };

    return { add, countXY, resolvePushY };
  }

  // Sparse fallback: nested SMI Map<cy, Map<cx, Rect[]>>
  const rows = new Map<number, Map<number, TopologyLabelRect[]>>();
  const add = (x: number, y: number, width: number, height: number) => {
    const cx = Math.floor(x / cellW);
    const cy = Math.floor(y / cellH);
    let row = rows.get(cy);
    if (!row) { row = new Map(); rows.set(cy, row); }
    const cell = row.get(cx);
    const rect: TopologyLabelRect = { x, y, width, height };
    if (cell) cell.push(rect);
    else row.set(cx, [rect]);
  };
  for (let i = 0; i < obstacles.length; i += 1) {
    const o = obstacles[i];
    add(o.x, o.y, o.width, o.height);
  }
  const countXY = (x: number, y: number, expandedW: number, expandedH: number): number => {
    const cx = Math.floor(x / cellW);
    const cy = Math.floor(y / cellH);
    let hits = 0;
    for (let dy = -1; dy <= 1; dy += 1) {
      const row = rows.get(cy + dy);
      if (!row) continue;
      for (let dx = -1; dx <= 1; dx += 1) {
        const cell = row.get(cx + dx);
        if (!cell) continue;
        for (let k = 0; k < cell.length; k += 1) {
          const obstacle = cell[k];
          if (
            Math.abs(x - obstacle.x) * 2 < expandedW + obstacle.width
            && Math.abs(y - obstacle.y) * 2 < expandedH + obstacle.height
          ) {
            hits += 1;
          }
        }
      }
    }
    return hits;
  };
  const resolvePushY = (
    x: number,
    y: number,
    expandedW: number,
    expandedH: number,
    labelGap: number,
    halfCandidateH: number,
  ): number => {
    const cx = Math.floor(x / cellW);
    const cy = Math.floor(y / cellH);
    let nextY = Number.NEGATIVE_INFINITY;
    for (let dy = -1; dy <= 1; dy += 1) {
      const row = rows.get(cy + dy);
      if (!row) continue;
      for (let dx = -1; dx <= 1; dx += 1) {
        const cell = row.get(cx + dx);
        if (!cell) continue;
        for (let k = 0; k < cell.length; k += 1) {
          const obstacle = cell[k];
          if (
            Math.abs(x - obstacle.x) * 2 < expandedW + obstacle.width
            && Math.abs(y - obstacle.y) * 2 < expandedH + obstacle.height
          ) {
            const candidateY = obstacle.y + safeHalfExtent(obstacle.height) + labelGap + halfCandidateH;
            if (candidateY > nextY) nextY = candidateY;
          }
        }
      }
    }
    return nextY;
  };
  return { add, countXY, resolvePushY };
};

// Sweep columns in both directions. Partitioning into Y-connected components
// (separated by > 4px) lets flat rows resolve in O(m log m) without building a
// global segment tree, while general overlapping bands use a tight local tree.
export function topologyLabelSpacing(nodes: Array<TopologyLabelPoint & { id: string }>) {
  const rows: Array<TopologyLabelPoint & { id: string }> = [];
  for (let i = 0; i < nodes.length; i += 1) {
    const p = nodes[i];
    if (Number.isFinite(p.x) && Number.isFinite(p.y)) rows.push(p);
  }
  const n = rows.length;
  const distances = new Map<string, number>();
  if (n < 2) return distances;
  rows.sort((a, b) => a.y - b.y);

  const recordDistance = (id: string, dist: number) => {
    const existing = distances.get(id);
    if (existing === undefined || dist < existing) distances.set(id, dist);
  };

  let cStart = 0;
  while (cStart < n) {
    let cEnd = cStart + 1;
    while (cEnd < n && rows[cEnd].y - rows[cEnd - 1].y <= 4) cEnd += 1;
    const m = cEnd - cStart;
    if (m === 2) {
      const a = rows[cStart];
      const b = rows[cStart + 1];
      const dist = Math.abs(a.x - b.x);
      if (dist > 0) {
        recordDistance(a.id, dist);
        recordDistance(b.id, dist);
      }
    } else if (m > 2) {
      if (rows[cEnd - 1].y - rows[cStart].y <= 4) {
        // All nodes in this component lie within 4px vertically of one another.
        const band = rows.slice(cStart, cEnd).sort((a, b) => a.x - b.x);
        let runStart = 0;
        let prevX = Number.NEGATIVE_INFINITY;
        while (runStart < m) {
          const x = band[runStart].x;
          let runEnd = runStart + 1;
          while (runEnd < m && band[runEnd].x === x) runEnd += 1;
          const leftDist = prevX !== Number.NEGATIVE_INFINITY ? x - prevX : Number.POSITIVE_INFINITY;
          const rightDist = runEnd < m ? band[runEnd].x - x : Number.POSITIVE_INFINITY;
          const nearest = leftDist < rightDist ? leftDist : rightDist;
          if (nearest !== Number.POSITIVE_INFINITY) {
            for (let k = runStart; k < runEnd; k += 1) {
              recordDistance(band[k].id, nearest);
            }
          }
          prevX = x;
          runStart = runEnd;
        }
      } else {
        // Overlapping vertical band spanning > 4px: local 2-direction segment tree.
        const columns = new Array<number>(m);
        const left = new Int32Array(m);
        const right = new Int32Array(m);
        let lo = 0;
        let hi = 0;
        for (let i = 0; i < m; i += 1) {
          columns[i] = i;
          const y = rows[cStart + i].y;
          while (y - rows[cStart + lo].y > 4) lo += 1;
          while (hi < m && rows[cStart + hi].y - y <= 4) hi += 1;
          left[i] = lo;
          right[i] = hi;
        }
        columns.sort((a, b) => rows[cStart + a].x - rows[cStart + b].x);
        const minDist = new Float64Array(m);
        minDist.fill(Number.POSITIVE_INFINITY);
        const tree = new Float64Array(2 * m);
        for (let dirIdx = 0; dirIdx < 2; dirIdx += 1) {
          const direction = dirIdx === 0 ? 1 : -1;
          tree.fill(Number.NEGATIVE_INFINITY);
          if (direction < 0) columns.reverse();
          for (let start = 0; start < m;) {
            const x = rows[cStart + columns[start]].x * direction;
            let end = start;
            while (end < m && rows[cStart + columns[end]].x * direction === x) {
              const i = columns[end++];
              let nearest = Number.NEGATIVE_INFINITY;
              for (let l = left[i] + m, r = right[i] + m; l < r; l >>= 1, r >>= 1) {
                if (l & 1) {
                  const v = tree[l++];
                  if (v > nearest) nearest = v;
                }
                if (r & 1) {
                  const v = tree[--r];
                  if (v > nearest) nearest = v;
                }
              }
              if (nearest !== Number.NEGATIVE_INFINITY) {
                const dist = x - nearest;
                if (dist < minDist[i]) minDist[i] = dist;
              }
            }
            // Equal-X neighbours do not constrain the label width.
            while (start < end) {
              let i = columns[start++] + m;
              tree[i] = x;
              while (i > 1) {
                i >>= 1;
                const a = tree[2 * i];
                const b = tree[2 * i + 1];
                tree[i] = a > b ? a : b;
              }
            }
          }
        }
        for (let i = 0; i < m; i += 1) {
          const dist = minDist[i];
          if (dist !== Number.POSITIVE_INFINITY) recordDistance(rows[cStart + i].id, dist);
        }
      }
    }
    cStart = cEnd;
  }
  return distances;
}

const labelOrder = new Intl.Collator(undefined, { numeric: true, sensitivity: 'base' });

export type TopologyDeviceLabelCandidate = TopologyLabelRect & { id: string };

export type TopologyDeviceLabelLocalResult = {
  /**
   * Updated placements for changed candidates when `usedLocalPath` is true,
   * or the complete placement map when `usedLocalPath` is false (full fallback).
   * Merging `updated` into `previousPlacements` yields the exact same result as
   * `resolveTopologyDeviceLabelPlacements(candidates, glyphObstacles, gap)`.
   */
  updated: Record<string, TopologyLabelPoint>;
  changedIds: string[];
  usedLocalPath: boolean;
};

type NormalizedDeviceLabelCandidate = {
  id: string;
  x: number;
  y: number;
  width: number;
  height: number;
};

const normalizeDeviceLabelCandidates = (
  candidates: TopologyDeviceLabelCandidate[],
): NormalizedDeviceLabelCandidate[] => {
  const ordered: NormalizedDeviceLabelCandidate[] = [];
  for (let i = 0; i < candidates.length; i += 1) {
    const candidate = candidates[i];
    if (!candidate.id || !Number.isFinite(candidate.x) || !Number.isFinite(candidate.y)) continue;
    const rawW = finite(candidate.width, 1);
    const rawH = finite(candidate.height, 1);
    ordered.push({
      id: candidate.id,
      x: candidate.x,
      y: candidate.y,
      width: rawW > 1 ? rawW : 1,
      height: rawH > 1 ? rawH : 1,
    });
  }
  return ordered;
};

const compareDeviceLabelCandidates = (
  left: NormalizedDeviceLabelCandidate,
  right: NormalizedDeviceLabelCandidate,
): number => left.y - right.y || labelOrder.compare(left.id, right.id);

/**
 * Keep device names below their preferred anchor when they would cover a node
 * glyph or another name. Stable top-to-bottom placement keeps the default
 * layout unchanged wherever its labels already fit.
 */
export const resolveTopologyDeviceLabelPlacements = (
  candidates: TopologyDeviceLabelCandidate[],
  glyphObstacles: TopologyLabelRect[],
  gap = DEFAULT_GAP,
): Record<string, TopologyLabelPoint> => {
  const labelGap = Math.max(0, finite(gap, DEFAULT_GAP));
  const ordered = normalizeDeviceLabelCandidates(candidates);
  ordered.sort(compareDeviceLabelCandidates);
  const grid = createSpatialGrid(glyphObstacles, ordered, labelGap);
  const result: Record<string, TopologyLabelPoint> = {};
  const obstacleCount = glyphObstacles.length;
  const twoGap = labelGap * 2;
  for (let placedCount = 0; placedCount < ordered.length; placedCount += 1) {
    const candidate = ordered[placedCount];
    let y = candidate.y;
    const expandedW = candidate.width + twoGap;
    const expandedH = candidate.height + twoGap;
    const halfH = candidate.height / 2;
    const maxAttempts = obstacleCount + placedCount;
    for (let attempt = 0; attempt <= maxAttempts; attempt += 1) {
      const nextY = grid.resolvePushY(candidate.x, y, expandedW, expandedH, labelGap, halfH);
      if (nextY === Number.NEGATIVE_INFINITY || nextY <= y + LABEL_PUSH_EPSILON) break;
      y = nextY;
    }
    result[candidate.id] = { x: candidate.x, y };
    grid.add(candidate.x, y, candidate.width, candidate.height);
  }
  return result;
};

type Aabb = { left: number; right: number; top: number; bottom: number };

const normalizedExtent = (value: number): number => {
  const parsed = Number(value);
  return Number.isFinite(parsed) && parsed > 1 ? parsed : 1;
};

/**
 * Incrementally re-solve device label placements after a localized move (such
 * as dragging one or a few nodes). Merging `result.updated` into
 * `previousPlacements` produces the exact same placement map as
 * `resolveTopologyDeviceLabelPlacements(candidates, glyphObstacles, gap)`,
 * while avoiding a full global solve and avoiding 10k-object allocations when
 * the dirty neighborhood stays local. Falls back automatically to a full solve
 * when the dirty region grows past a quarter of the graph or when
 * `previousPlacements` is incomplete.
 */
export const resolveTopologyDeviceLabelPlacementsLocal = (
  candidates: TopologyDeviceLabelCandidate[],
  glyphObstacles: TopologyLabelRect[],
  previousPlacements: Record<string, TopologyLabelPoint>,
  dirtyRegions: TopologyLabelRect[],
  gap = DEFAULT_GAP,
): TopologyDeviceLabelLocalResult => {
  const labelGap = Math.max(0, finite(gap, DEFAULT_GAP));
  const rawCount = candidates.length;

  const fallbackFullSolve = (): TopologyDeviceLabelLocalResult => {
    const placements = resolveTopologyDeviceLabelPlacements(candidates, glyphObstacles, labelGap);
    const changedIds: string[] = [];
    for (let i = 0; i < rawCount; i += 1) {
      const c = candidates[i];
      if (!c.id || !Number.isFinite(c.x) || !Number.isFinite(c.y)) continue;
      const prev = previousPlacements[c.id];
      const next = placements[c.id];
      if (!prev || !next || prev.x !== next.x || prev.y !== next.y) changedIds.push(c.id);
    }
    return { updated: placements, changedIds, usedLocalPath: false };
  };

  if (rawCount === 0) return { updated: {}, changedIds: [], usedLocalPath: true };
  if (rawCount < 64) return fallbackFullSolve();

  const dirtyBoxes: Aabb[] = [];
  for (let i = 0; i < dirtyRegions.length; i += 1) {
    const r = dirtyRegions[i];
    if (!Number.isFinite(r.x) || !Number.isFinite(r.y)) continue;
    const hw = normalizedExtent(r.width) / 2;
    const hh = normalizedExtent(r.height) / 2;
    dirtyBoxes.push({ left: r.x - hw, right: r.x + hw, top: r.y - hh, bottom: r.y + hh });
  }
  if (dirtyRegions.length > 0 && dirtyBoxes.length === 0) return fallbackFullSolve();

  const maxLocalDirty = Math.max(256, rawCount >> 2);
  const isDirty = new Uint8Array(rawCount);
  const prevX = new Float64Array(rawCount);
  const prevY = new Float64Array(rawCount);
  const candW = new Float64Array(rawCount);
  const candH = new Float64Array(rawCount);
  let dirtyCount = 0;
  let validCount = 0;
  const initialDirtyCount = dirtyBoxes.length;

  let initMinX = Number.POSITIVE_INFINITY;
  let initMaxX = Number.NEGATIVE_INFINITY;
  let initMinY = Number.POSITIVE_INFINITY;
  let initMaxY = Number.NEGATIVE_INFINITY;
  for (let d = 0; d < initialDirtyCount; d += 1) {
    const b = dirtyBoxes[d];
    if (b.left < initMinX) initMinX = b.left;
    if (b.right > initMaxX) initMaxX = b.right;
    if (b.top < initMinY) initMinY = b.top;
    if (b.bottom > initMaxY) initMaxY = b.bottom;
  }
  initMinX -= labelGap;
  initMaxX += labelGap;
  initMinY -= labelGap;
  initMaxY += labelGap;

  // Single pass over candidates: read previousPlacements once into flat
  // Float64Arrays and seed dirty candidates overlapping initial dirty regions.
  for (let i = 0; i < rawCount; i += 1) {
    const c = candidates[i];
    if (!c.id || !Number.isFinite(c.x) || !Number.isFinite(c.y)) {
      prevX[i] = Number.NaN;
      continue;
    }
    validCount += 1;
    const prev = previousPlacements[c.id];
    if (!prev || !Number.isFinite(prev.x) || !Number.isFinite(prev.y)) {
      return fallbackFullSolve();
    }
    const px = prev.x;
    const py = prev.y;
    const w = normalizedExtent(c.width);
    const h = normalizedExtent(c.height);
    prevX[i] = px;
    prevY[i] = py;
    candW[i] = w;
    candH[i] = h;
    if (initialDirtyCount === 0) continue;
    const hw = w * 0.5;
    const left = (c.x < px ? c.x : px) - hw;
    if (left >= initMaxX) continue;
    const right = (c.x > px ? c.x : px) + hw;
    if (right <= initMinX) continue;
    const hh = h * 0.5;
    const top = (c.y < py ? c.y : py) - hh;
    if (top >= initMaxY) continue;
    const bottom = (c.y > py ? c.y : py) + hh;
    if (bottom <= initMinY) continue;
    for (let d = 0; d < initialDirtyCount; d += 1) {
      const box = dirtyBoxes[d];
      if (
        left < box.right + labelGap
        && right + labelGap > box.left
        && top < box.bottom + labelGap
        && bottom + labelGap > box.top
      ) {
        isDirty[i] = 1;
        dirtyCount += 1;
        if (dirtyCount > maxLocalDirty) return fallbackFullSolve();
        dirtyBoxes.push({ left, right, top, bottom });
        break;
      }
    }
  }

  if (validCount === 0 || dirtyCount === 0) {
    return { updated: {}, changedIds: [], usedLocalPath: true };
  }

  let dirtyFrontierStart = initialDirtyCount;
  const expandDirtyClosure = (): boolean => {
    while (dirtyFrontierStart < dirtyBoxes.length) {
      const frontierEnd = dirtyBoxes.length;
      let fMinX = Number.POSITIVE_INFINITY;
      let fMaxX = Number.NEGATIVE_INFINITY;
      let fMinY = Number.POSITIVE_INFINITY;
      let fMaxY = Number.NEGATIVE_INFINITY;
      for (let d = dirtyFrontierStart; d < frontierEnd; d += 1) {
        const b = dirtyBoxes[d];
        if (b.left < fMinX) fMinX = b.left;
        if (b.right > fMaxX) fMaxX = b.right;
        if (b.top < fMinY) fMinY = b.top;
        if (b.bottom > fMaxY) fMaxY = b.bottom;
      }
      fMinX -= labelGap;
      fMaxX += labelGap;
      fMinY -= labelGap;
      fMaxY += labelGap;
      for (let i = 0; i < rawCount; i += 1) {
        if (isDirty[i]) continue;
        const px = prevX[i];
        if (px !== px) continue; // NaN sentinel for skipped invalid candidate
        const c = candidates[i];
        const hw = candW[i] * 0.5;
        const left = (c.x < px ? c.x : px) - hw;
        if (left >= fMaxX) continue;
        const right = (c.x > px ? c.x : px) + hw;
        if (right <= fMinX) continue;
        const py = prevY[i];
        const hh = candH[i] * 0.5;
        const top = (c.y < py ? c.y : py) - hh;
        if (top >= fMaxY) continue;
        const bottom = (c.y > py ? c.y : py) + hh;
        if (bottom <= fMinY) continue;
        for (let d = dirtyFrontierStart; d < frontierEnd; d += 1) {
          const box = dirtyBoxes[d];
          if (
            left < box.right + labelGap
            && right + labelGap > box.left
            && top < box.bottom + labelGap
            && bottom + labelGap > box.top
          ) {
            isDirty[i] = 1;
            dirtyCount += 1;
            if (dirtyCount > maxLocalDirty) return false;
            dirtyBoxes.push({ left, right, top, bottom });
            break;
          }
        }
      }
      dirtyFrontierStart = frontierEnd;
    }
    return true;
  };

  if (!expandDirtyClosure()) return fallbackFullSolve();

  const twoGap = labelGap * 2;
  const maxAttempts = glyphObstacles.length + validCount;
  let yBandMargin = 256;

  // Solve the dirty subset in exact global (y, labelOrder) order within a
  // tight X/Y neighborhood. If any newly-placed dirty label pushes into a
  // static neighbor or approaches the Y-band edge, expand and retry locally.
  for (let round = 0; round < 6; round += 1) {
    let bandMinX = Number.POSITIVE_INFINITY;
    let bandMaxX = Number.NEGATIVE_INFINITY;
    let bandMinY = Number.POSITIVE_INFINITY;
    let bandMaxY = Number.NEGATIVE_INFINITY;
    const dirtyItems: NormalizedDeviceLabelCandidate[] = [];
    for (let i = 0; i < rawCount; i += 1) {
      if (!isDirty[i]) continue;
      const c = candidates[i];
      const w = candW[i];
      const h = candH[i];
      const py = prevY[i];
      const hw = w * 0.5;
      const hh = h * 0.5;
      const top = (c.y < py ? c.y : py) - hh;
      const bottom = (c.y > py ? c.y : py) + hh;
      if (c.x - hw < bandMinX) bandMinX = c.x - hw;
      if (c.x + hw > bandMaxX) bandMaxX = c.x + hw;
      if (top < bandMinY) bandMinY = top;
      if (bottom > bandMaxY) bandMaxY = bottom;
      dirtyItems.push({ id: c.id, x: c.x, y: c.y, width: w, height: h });
    }
    const xPadMin = bandMinX - labelGap;
    const xPadMax = bandMaxX + labelGap;
    const yPadMin = bandMinY - labelGap - yBandMargin;
    const yPadMax = bandMaxY + labelGap + yBandMargin;

    const bandGlyphs: TopologyLabelRect[] = [];
    for (let i = 0; i < glyphObstacles.length; i += 1) {
      const g = glyphObstacles[i];
      const hw = normalizedExtent(g.width) * 0.5;
      if (g.x + hw <= xPadMin || g.x - hw >= xPadMax) continue;
      const hh = normalizedExtent(g.height) * 0.5;
      if (g.y + hh <= yPadMin || g.y - hh >= yPadMax) continue;
      bandGlyphs.push(g);
    }

    type LocalStaticItem = NormalizedDeviceLabelCandidate & { rawIndex: number; corr: Aabb };
    const bandStaticItems: LocalStaticItem[] = [];
    const bandCandidatesForGrid: TopologyLabelRect[] = dirtyItems.slice();
    for (let i = 0; i < rawCount; i += 1) {
      if (isDirty[i]) continue;
      const px = prevX[i];
      if (px !== px) continue;
      const c = candidates[i];
      const w = candW[i];
      const hw = w * 0.5;
      const left = (c.x < px ? c.x : px) - hw;
      if (left >= xPadMax) continue;
      const right = (c.x > px ? c.x : px) + hw;
      if (right <= xPadMin) continue;
      const py = prevY[i];
      const h = candH[i];
      const hh = h * 0.5;
      const top = (c.y < py ? c.y : py) - hh;
      if (top >= yPadMax) continue;
      const bottom = (c.y > py ? c.y : py) + hh;
      if (bottom <= yPadMin) continue;
      const item: LocalStaticItem = {
        id: c.id,
        x: c.x,
        y: c.y,
        width: w,
        height: h,
        rawIndex: i,
        corr: { left, right, top, bottom },
      };
      bandStaticItems.push(item);
      bandCandidatesForGrid.push(item);
    }

    dirtyItems.sort(compareDeviceLabelCandidates);
    bandStaticItems.sort(compareDeviceLabelCandidates);

    const grid = createSpatialGrid(bandGlyphs, bandCandidatesForGrid, labelGap);
    const dirtyPlaced: TopologyLabelRect[] = [];
    const updated: Record<string, TopologyLabelPoint> = {};
    const changedIds: string[] = [];
    let promoted = false;
    let exceededYBand = false;
    let di = 0;
    let si = 0;

    while (di < dirtyItems.length || si < bandStaticItems.length) {
      const takeDirty = si >= bandStaticItems.length
        || (di < dirtyItems.length && compareDeviceLabelCandidates(dirtyItems[di], bandStaticItems[si]) <= 0);
      if (takeDirty) {
        const candidate = dirtyItems[di++];
        let y = candidate.y;
        const expandedW = candidate.width + twoGap;
        const expandedH = candidate.height + twoGap;
        const halfH = candidate.height / 2;
        for (let attempt = 0; attempt <= maxAttempts; attempt += 1) {
          const nextY = grid.resolvePushY(candidate.x, y, expandedW, expandedH, labelGap, halfH);
          if (nextY === Number.NEGATIVE_INFINITY || nextY <= y + LABEL_PUSH_EPSILON) break;
          y = nextY;
        }
        if (y + halfH + labelGap >= yPadMax) {
          exceededYBand = true;
          break;
        }
        const prev = previousPlacements[candidate.id];
        if (candidate.x !== prev.x || y !== prev.y) {
          updated[candidate.id] = { x: candidate.x, y };
          changedIds.push(candidate.id);
        }
        grid.add(candidate.x, y, candidate.width, candidate.height);
        dirtyPlaced.push({ x: candidate.x, y, width: candidate.width, height: candidate.height });
      } else {
        const item = bandStaticItems[si++];
        const corr = item.corr;
        let hit = false;
        for (let p = 0; p < dirtyPlaced.length; p += 1) {
          const dp = dirtyPlaced[p];
          const dhw = dp.width / 2;
          const dhh = dp.height / 2;
          if (
            corr.left < dp.x + dhw + labelGap
            && corr.right + labelGap > dp.x - dhw
            && corr.top < dp.y + dhh + labelGap
            && corr.bottom + labelGap > dp.y - dhh
          ) {
            hit = true;
            break;
          }
        }
        if (hit) {
          isDirty[item.rawIndex] = 1;
          dirtyCount += 1;
          if (dirtyCount > maxLocalDirty) return fallbackFullSolve();
          dirtyBoxes.push(corr);
          promoted = true;
        } else {
          const prev = previousPlacements[item.id];
          grid.add(prev.x, prev.y, item.width, item.height);
        }
      }
    }

    if (exceededYBand) {
      yBandMargin *= 4;
      continue;
    }

    if (promoted) {
      if (!expandDirtyClosure()) return fallbackFullSolve();
      continue;
    }

    return { updated, changedIds, usedLocalPath: true };
  }

  return fallbackFullSolve();
};

const clampPoint = (point: TopologyLabelPoint, bounds: TopologyLabelLayoutBounds | undefined, width: number, height: number) => {
  if (!bounds) return point;
  const halfWidth = Math.max(0, width / 2);
  const halfHeight = Math.max(0, height / 2);
  return { x: Math.max(bounds.minX + halfWidth, Math.min(bounds.maxX - halfWidth, point.x)), y: Math.max(bounds.minY + halfHeight, Math.min(bounds.maxY - halfHeight, point.y)), };
};

const candidateOffsets = (
  candidate: TopologyPortLabelCandidate,
): TopologyLabelPoint[] => {
  // Zero-length edges may supply {0, 0} normal/tangent vectors. Substitute
  // deterministic unit fallback axes so the first 6 fan directions stay
  // distinct instead of collapsing onto {0, 0}.
  const rawNormal = normalize(candidate.normal || { x: 0, y: 1 });
  const normal = rawNormal.x === 0 && rawNormal.y === 0 ? { x: 0, y: 1 } : rawNormal;
  const rawTangent = normalize(candidate.tangent || { x: 1, y: 0 });
  const tangent = rawTangent.x === 0 && rawTangent.y === 0 ? { x: -normal.y, y: normal.x } : rawTangent;
  const perpendicular = { x: -tangent.y, y: tangent.x };
  const fanDirections = [
    normal,
    { x: -normal.x, y: -normal.y },
    perpendicular,
    { x: -perpendicular.x, y: -perpendicular.y },
    tangent,
    { x: -tangent.x, y: -tangent.y },
    { x: 0, y: 1 },
    { x: 0, y: -1 },
    { x: 1, y: 0 },
    { x: -1, y: 0 },
  ];
  const offsets: TopologyLabelPoint[] = [{ x: 0, y: 0 }];
  for (let d = 0; d < fanDirections.length; d += 1) {
    const unit = normalize(fanDirections[d]);
    for (let k = 0; k < PORT_FAN_DISTANCES.length; k += 1) {
      const distance = PORT_FAN_DISTANCES[k];
      offsets.push({ x: unit.x * distance, y: unit.y * distance });
    }
  }
  return offsets;
};

/**
 * Place endpoint labels without letting their background boxes cover device
 * names, node glyphs, or one another. The input point is the preferred anchor
 * produced by the graph router; all fallback positions are deterministic.
 */
export const resolveTopologyPortLabelPlacements = (
  candidates: TopologyPortLabelCandidate[],
  obstacles: TopologyLabelRect[] = [],
  options: TopologyLabelLayoutOptions = {},
): Record<string, TopologyPortLabelPlacement> => {
  const gap = Math.max(0, finite(options.gap, DEFAULT_GAP));
  const ordered: TopologyPortLabelCandidate[] = [];
  for (let i = 0; i < candidates.length; i += 1) {
    const candidate = candidates[i];
    if (candidate.id && Number.isFinite(candidate.x) && Number.isFinite(candidate.y)) {
      ordered.push(candidate);
    }
  }
  ordered.sort((left, right) => (
    Number(right.priority || 0) - Number(left.priority || 0)
    || labelOrder.compare(left.id, right.id)
  ));
  const grid = createSpatialGrid(obstacles, ordered, gap);
  const result: Record<string, TopologyPortLabelPlacement> = {};
  const twoGap = gap * 2;
  for (let i = 0; i < ordered.length; i += 1) {
    const candidate = ordered[i];
    const width = Math.max(1, finite(candidate.width, 1));
    const height = Math.max(1, finite(candidate.height, 1));
    const expandedW = width + twoGap;
    const expandedH = height + twoGap;
    const priority = Number(candidate.priority || 0);
    let bestPoint: TopologyLabelPoint | null = null;
    let bestCollisions = 0;
    let bestScore = Number.POSITIVE_INFINITY;
    const offsets = candidateOffsets(candidate);
    for (let k = 0; k < offsets.length; k += 1) {
      const offset = offsets[k];
      const unclamped = { x: candidate.x + offset.x, y: candidate.y + offset.y };
      const point = clampPoint(unclamped, options.bounds, expandedW, expandedH);
      const collisions = grid.countXY(point.x, point.y, expandedW, expandedH);
      const displacement = Math.hypot(point.x - candidate.x, point.y - candidate.y);
      const score = collisions * 100000 + displacement;
      if (score < bestScore) {
        bestScore = score;
        bestPoint = point;
        bestCollisions = collisions;
      }
      if (score === 0) break;
    }
    const placementPoint = bestPoint || { x: candidate.x, y: candidate.y };
    const hidden = Boolean(options.hideOnCollision && bestCollisions > 0 && priority < 100);
    result[candidate.id] = { x: placementPoint.x, y: placementPoint.y, hidden };
    if (!hidden) {
      // Insert unpadded label box so `countXY(..., width + 2*gap, height + 2*gap)`
      // enforces exactly `gap` clearance between port labels (matching device
      // labels) instead of double-counting `2 * gap`.
      grid.add(placementPoint.x, placementPoint.y, width, height);
    }
  }
  return result;
};

