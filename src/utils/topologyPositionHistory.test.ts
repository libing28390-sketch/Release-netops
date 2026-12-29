import { describe, expect, it } from 'vitest';
import { restorePositions, snapshotPositions } from './topologyPositionHistory';

describe('topology position history', () => {
  it('shares unchanged blocks across 10k nodes without mutating earlier coordinates', () => {
    const points = Object.fromEntries(Array.from({ length: 10000 }, (_, i) =>
      [String(i), { x: i - 0.5, y: i / 3 }]));
    const first = snapshotPositions(points);
    points['5000'].x = -97.125;
    const second = snapshotPositions(points, first);
    expect(second.ids).toBe(first.ids);
    expect(second.blocks.filter((b, i) => b !== first.blocks[i])).toHaveLength(1);
    expect(restorePositions(first)['5000'].x).toBe(4999.5);
    const restored = restorePositions(second);
    restored['5000'].x = 0;
    expect(restorePositions(second)['5000'].x).toBe(-97.125);
    expect(restorePositions(second)['9999']).toEqual(points['9999']);
  });

  it('handles empty layouts and different devices with the same positions', () => {
    const a = snapshotPositions({ a: { x: 1, y: 2 } });
    const b = snapshotPositions({ b: { x: 1, y: 2 } }, a);
    expect(restorePositions(b)).toEqual({ b: { x: 1, y: 2 } });
    expect(restorePositions(snapshotPositions({}, b))).toEqual({});
  });
});
