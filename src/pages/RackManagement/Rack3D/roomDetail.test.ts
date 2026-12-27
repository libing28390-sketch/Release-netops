import { describe, expect, it } from 'vitest';
import { aisleHardware, cabinetHardware, rackPoint, tileRepeat } from './roomDetail';

describe('room detail geometry', () => {
  it('keeps a consistent tile pitch along and across the cold aisle', () => {
    expect([.1, .6, 1.2, 5.88, 12].map(tileRepeat)).toEqual([1, 1, 2, 10, 20]);
  });

  it('rotates a scaled front offset with the cabinet, including quarter turns', () => {
    const point = rackPoint([3, 1, -4], Math.PI / 2, [.5, 1.5, 2], [-.3, .4, .5]);
    expect(point[0]).toBeCloseTo(4);
    expect(point[1]).toBeCloseTo(1.6);
    expect(point[2]).toBeCloseTo(-3.85);
    expect(rackPoint([0, 1, 0], Math.PI, [1, 1, 1], [0, 0, .5])[2]).toBeCloseTo(-.5);
  });

  it('batches metalwork and keeps it inside the base cabinet pitch', () => {
    const rack = cabinetHardware();
    rack.computeBoundingBox();
    expect(rack.boundingBox!.max.x).toBeLessThan(.42);
    expect(rack.attributes.color.count).toBe(rack.attributes.position.count);
    expect(rack.groups).toHaveLength(0);
    rack.dispose();
  });

  it('fits the end door rails to a variable aisle width', () => {
    for (const width of [.9, 1.2, 1.8]) {
      const frame = aisleHardware(6, width, 2.02);
      frame.computeBoundingBox();
      expect(frame.boundingBox!.max.z).toBeCloseTo(width / 2);
      expect(frame.boundingBox!.min.z).toBeCloseTo(-width / 2);
      frame.dispose();
    }
  });
});
