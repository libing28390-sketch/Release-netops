import type { DiffLine } from '../types';

export function normalizeConfigForDiff(content: string): string {
  const volatilePatterns = [
    /^\s*!?\s*(last configuration change|current configuration|time source is)/i,
    /^\s*#\s*(last commit|generated at)/i,
    /^\s*(return|end)\s*$/i,
    /^\s*(?:<[A-Za-z0-9_.:-]{1,128}>?|\[[A-Za-z0-9_.:-]{1,128}\]?)\s*$/i,
    /^\s*[A-Za-z0-9_.:-]+(?:\([^)]*\))?[#>]\s*$/i,
  ];
  const lines = String(content || '') .replace(/\r\n/g, '\n') .replace(/\r/g, '\n') .split('\n') .map((line) => line.replace(/\s+$/, ''))
    .filter((line) => !volatilePatterns.some((pattern) => pattern.test(line)))
    // CLI output frequently inserts blank lines between otherwise identical
    // configuration blocks; they are formatting noise in normalized mode.
    .filter((line) => line.trim().length > 0);
  return `${lines.join('\n').trim()}\n`;
}

const MAX_MYERS_LINES = 20_000;
const MAX_MYERS_D = 2_500;

/**
 * Compute a unified diff between two text contents using a prefix/suffix-trimmed
 * Myers diff algorithm with linear memory for common edits and a safe cap/fallback
 * for very large diffs so the browser never OOMs.
 */
export function computeDiff(oldText: string, newText: string): DiffLine[] {
  const oldLines = oldText.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
  const newLines = newText.replace(/\r\n/g, '\n').replace(/\r/g, '\n').split('\n');
  const m = oldLines.length;
  const n = newLines.length;

  let prefix = 0;
  while (prefix < m && prefix < n && oldLines[prefix] === newLines[prefix]) {
    prefix++;
  }

  let suffix = 0;
  while (
    suffix < m - prefix
    && suffix < n - prefix
    && oldLines[m - 1 - suffix] === newLines[n - 1 - suffix]
  ) {
    suffix++;
  }

  const result: DiffLine[] = [];
  for (let i = 0; i < prefix; i++) {
    result.push({ type: 'context', lineA: i + 1, lineB: i + 1, content: oldLines[i] });
  }

  const midOldLen = m - prefix - suffix;
  const midNewLen = n - prefix - suffix;

  if (midOldLen === 0) {
    for (let j = 0; j < midNewLen; j++) {
      result.push({ type: 'add', lineB: prefix + j + 1, content: newLines[prefix + j] });
    }
  } else if (midNewLen === 0) {
    for (let i = 0; i < midOldLen; i++) {
      result.push({ type: 'remove', lineA: prefix + i + 1, content: oldLines[prefix + i] });
    }
  } else {
    const midOps = computeMyersMiddle(oldLines, newLines, prefix, midOldLen, midNewLen);
    if (midOps) {
      for (const op of midOps) result.push(op);
    } else {
      // Safe linear-memory fallback when middle diff exceeds cap
      for (let i = 0; i < midOldLen; i++) {
        result.push({ type: 'remove', lineA: prefix + i + 1, content: oldLines[prefix + i] });
      }
      for (let j = 0; j < midNewLen; j++) {
        result.push({ type: 'add', lineB: prefix + j + 1, content: newLines[prefix + j] });
      }
    }
  }

  for (let s = 0; s < suffix; s++) {
    const oi = m - suffix + s;
    const ni = n - suffix + s;
    result.push({ type: 'context', lineA: oi + 1, lineB: ni + 1, content: oldLines[oi] });
  }

  return result;
}

function computeMyersMiddle(
  oldLines: string[],
  newLines: string[],
  offset: number,
  N: number,
  M: number,
): DiffLine[] | null {
  if (N + M > MAX_MYERS_LINES) return null;

  const maxD = Math.min(N + M, MAX_MYERS_D);
  const vOffset = maxD;
  const v = new Int32Array(2 * maxD + 1);
  const trace: Int32Array[] = [];

  let found = false;
  for (let d = 0; d <= maxD; d++) {
    for (let k = -d; k <= d; k += 2) {
      let x: number;
      if (d === 0) {
        x = 0;
      } else if (k === -d || (k !== d && v[vOffset + k - 1] < v[vOffset + k + 1])) {
        x = v[vOffset + k + 1];
      } else {
        x = v[vOffset + k - 1] + 1;
      }
      let y = x - k;
      while (x < N && y < M && oldLines[offset + x] === newLines[offset + y]) {
        x++;
        y++;
      }
      v[vOffset + k] = x;
      if (x >= N && y >= M) {
        trace.push(v.slice(vOffset - d, vOffset + d + 1));
        found = true;
        break;
      }
    }
    if (found) break;
    trace.push(v.slice(vOffset - d, vOffset + d + 1));
  }

  if (!found) return null;

  const ops: DiffLine[] = [];
  let x = N;
  let y = M;

  for (let d = trace.length - 1; d > 0; d--) {
    const prevV = trace[d - 1];
    const prevBase = d - 1;
    const k = x - y;
    let prevK: number;
    if (k === -d || (k !== d && prevV[k - 1 + prevBase] < prevV[k + 1 + prevBase])) {
      prevK = k + 1;
    } else {
      prevK = k - 1;
    }
    const prevX = prevV[prevK + prevBase];
    const prevY = prevX - prevK;

    while (x > prevX && y > prevY) {
      x--;
      y--;
      ops.push({
        type: 'context',
        lineA: offset + x + 1,
        lineB: offset + y + 1,
        content: oldLines[offset + x],
      });
    }

    if (x === prevX) {
      y--;
      ops.push({ type: 'add', lineB: offset + y + 1, content: newLines[offset + y] });
    } else {
      x--;
      ops.push({ type: 'remove', lineA: offset + x + 1, content: oldLines[offset + x] });
    }
  }

  while (x > 0 && y > 0) {
    x--;
    y--;
    ops.push({
      type: 'context',
      lineA: offset + x + 1,
      lineB: offset + y + 1,
      content: oldLines[offset + x],
    });
  }

  ops.reverse();
  return ops;
}

export interface SideBySideRow {
  originalIndex: number;
  rowType: 'context' | 'add' | 'remove';
  leftLine: number | null;
  rightLine: number | null;
  leftContent: string;
  rightContent: string;
}

export interface DiffChangeBlock { startChangeIdx: number; endChangeIdx: number; label: string; searchText: string;}

export interface DiffRenderEntry { line: DiffLine; originalIndex: number;}

export function filterDiffChangeBlocks(blocks: DiffChangeBlock[], query: string) {
  const q = query.trim().toLowerCase();
  return q ? blocks.filter((block) => block.label.toLowerCase().includes(q) || block.searchText.includes(q)) : blocks;
}

export function buildDiffDerivedData(
  diffLines: DiffLine[],
  onlyChanges: boolean,
  blockQuery: string,
  language: string,
) {
  const activeChangeLineIndexes: number[] = [];
  const renderedDiffLines: DiffRenderEntry[] = [];
  diffLines.forEach((line, originalIndex) => {
    if (line.type !== 'context') activeChangeLineIndexes.push(originalIndex);
    if (!onlyChanges || line.type !== 'context') renderedDiffLines.push({ line, originalIndex });
  });
  const fullSideBySideRows: SideBySideRow[] = renderedDiffLines.map(({ line, originalIndex }) => ({
    originalIndex,
    rowType: line.type,
    leftLine: line.type === 'add' ? null : line.lineA || null,
    rightLine: line.type === 'remove' ? null : line.lineB || null,
    leftContent: line.type === 'add' ? '' : line.content,
    rightContent: line.type === 'remove' ? '' : line.content,
  }));
  const diffChangeBlocks: DiffChangeBlock[] = [];
  const indexes = activeChangeLineIndexes;
  let start = 0;
  // Flush on a gap or at the end, so the final block follows the same rules.
  for (let end = 1; end <= indexes.length; end++) {
    if (end < indexes.length && indexes[end] - indexes[end - 1] <= 8) continue;
    const label = (diffLines[indexes[start]].content || '').trim();
    diffChangeBlocks.push({
      startChangeIdx: start,
      endChangeIdx: end - 1,
      label: label.length > 42 ? `${label.slice(0, 42)}...` : (label || (language === 'zh' ? '变更片段' : 'Change block')),
      searchText: indexes.slice(start, end).map((idx) => diffLines[idx].content || '').join(' ').toLowerCase(),
    });
    start = end;
  }
  return { activeChangeLineIndexes, renderedDiffLines, fullSideBySideRows, diffChangeBlocks, filteredDiffChangeBlocks: filterDiffChangeBlocks(diffChangeBlocks, blockQuery), };
}

