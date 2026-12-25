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

/**
 * Compute a unified diff between two text contents using LCS dynamic programming.
 * Returns an array of DiffLine objects representing context, add, and remove operations.
 */
export function computeDiff(oldText: string, newText: string): DiffLine[] {
  const oldLines = oldText.replace(/\r\n/g, '\n').split('\n');
  const newLines = newText.replace(/\r\n/g, '\n').split('\n');
  const m = oldLines.length;
  const n = newLines.length;
  // LCS dynamic programming — O(m*n) correctness, handles any offset
  const dp: number[][] = Array.from({ length: m + 1 }, () => new Array(n + 1).fill(0));
  for (let i = 1; i <= m; i++) {
    for (let j = 1; j <= n; j++) {
      if (oldLines[i - 1] === newLines[j - 1]) {
        dp[i][j] = dp[i - 1][j - 1] + 1;
      } else {
        dp[i][j] = Math.max(dp[i - 1][j], dp[i][j - 1]);
      }
    }
  }
  // Backtrack through dp table to reconstruct edit operations
  const ops: Array<{ type: 'context' | 'add' | 'remove'; oi?: number; ni?: number }> = [];
  let i = m, j = n;
  while (i > 0 || j > 0) {
    if (i > 0 && j > 0 && oldLines[i - 1] === newLines[j - 1]) {
      ops.push({ type: 'context', oi: i - 1, ni: j - 1 });
      i--; j--;
    } else if (j > 0 && (i === 0 || dp[i][j - 1] >= dp[i - 1][j])) {
      ops.push({ type: 'add', ni: j - 1 });
      j--;
    } else {
      ops.push({ type: 'remove', oi: i - 1 });
      i--;
    }
  }
  ops.reverse();
  return ops.map(op => {
    if (op.type === 'context') return { type: 'context', lineA: op.oi! + 1, lineB: op.ni! + 1, content: oldLines[op.oi!] };
    if (op.type === 'add')     return { type: 'add',     lineB: op.ni! + 1, content: newLines[op.ni!] };
    return                            { type: 'remove',  lineA: op.oi! + 1, content: oldLines[op.oi!] };
  });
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

