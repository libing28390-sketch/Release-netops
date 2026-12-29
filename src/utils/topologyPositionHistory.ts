/** Immutable undo data. Share unchanged blocks without limiting undo depth. */
type Positions = Record<string, { x: number; y: number }>;
const BLOCK = 128;
export type TopologyPositionSnapshot = { ids: string[]; blocks: Float64Array[] };

export function snapshotPositions(points: Positions, previous?: TopologyPositionSnapshot): TopologyPositionSnapshot {
  const keys = Object.keys(points);
  const ids = previous && keys.length === previous.ids.length && keys.every((id, i) => id === previous.ids[i])
    ? previous.ids : keys;
  const blocks: Float64Array[] = [];
  for (let start = 0; start < ids.length; start += BLOCK) {
    const end = Math.min(ids.length, start + BLOCK);
    const prior = previous?.blocks[blocks.length];
    const size = 2 * (end - start);
    let block = prior?.length === size ? prior : undefined;
    for (let i = start; i < end && block; i++) {
      const point = points[ids[i]], offset = 2 * (i - start);
      if (!Object.is(point.x, block[offset]) || !Object.is(point.y, block[offset + 1])) block = undefined;
    }
    if (!block) {
      block = new Float64Array(size);
      for (let i = start; i < end; i++) {
        const point = points[ids[i]], offset = 2 * (i - start);
        block[offset] = point.x;
        block[offset + 1] = point.y;
      }
    }
    blocks.push(block);
  }
  return { ids, blocks };
}

export function restorePositions({ ids, blocks }: TopologyPositionSnapshot): Positions {
  return Object.fromEntries(ids.map((id, i) => {
    const block = blocks[Math.floor(i / BLOCK)], offset = 2 * (i % BLOCK);
    return [id, { x: block[offset], y: block[offset + 1] }];
  }));
}
